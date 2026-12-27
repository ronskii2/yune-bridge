from __future__ import annotations

import argparse
import asyncio
import base64
import itertools
import json
import logging
import os
import platform
import secrets
import socket
import sys

import aiohttp
import aiohttp.abc
from aiohttp import web

log = logging.getLogger("claude_bridge")

CONFIG_DIR = os.environ.get("CLAUDE_BRIDGE_DATA") or os.path.expanduser("~/.yune-bridge")
CONFIG = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_ROOTS = ["~/code", "~/projects", "~/Projects", "~/Documents", "~/dev", "~"]
HEADERS = {"X-Lozhka": "1"}
MAX_FRAME = 80 * 1024 * 1024


def load() -> dict:
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(cfg: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


PENDING = os.path.join(CONFIG_DIR, "pending.json")

TEXT = {
    "no_code": {"ja": "サイトからコードを取得できませんでした: {error}", "en": "The site did not give a code: {error}",
                "ru": "Сайт не дал код: {error}"},
    "code": {"ja": "\n接続コード: {code}\nYune の「接続」→「マシンを接続」を開き、このコードを入力してください（有効期限 10 分）。\n",
             "en": "\nPairing code: {code}\nOpen Yune → Connections → Connect a machine and enter this code (valid for 10 minutes).\n",
             "ru": "\nКод привязки: {code}\nОткройте Yune → «Подключения» → «Подключить машину» и введите этот код (действует 10 минут).\n"},
    "paired": {"ja": "完了: 「{name}」を接続しました。起動: python -m claude_bridge.remote run",
               "en": "Done: “{name}” is connected. Start it: python -m claude_bridge.remote run",
               "ru": "Готово: «{name}» привязана. Запустите: python -m claude_bridge.remote run"},
    "expired": {"ja": "コードの有効期限が切れたか、拒否されました。もう一度接続してください",
                "en": "The code expired or was declined — run pairing again",
                "ru": "Код истёк или отклонён — запустите привязку заново"},
    "not_paired": {"ja": "このマシンはまだ接続されていません: python -m claude_bridge.remote pair <Yune のアドレス>",
                   "en": "This machine is not paired yet: python -m claude_bridge.remote pair <Yune address>",
                   "ru": "Машина не привязана: python -m claude_bridge.remote pair <адрес Yune>"},
    "computer": {"ja": "パソコン", "en": "Computer", "ru": "Компьютер"},
}


def lang() -> str:
    for value in (os.environ.get("YUNE_LANG"), load().get("lang") if os.path.exists(CONFIG) else None,
                  os.environ.get("LC_ALL"), os.environ.get("LANG")):
        code = (value or "").strip().lower()[:2]
        if code in ("ja", "en", "ru"):
            return code
    return "en"


def say(key: str, **kw) -> str:
    return TEXT[key][lang()].format(**kw)


async def pair(site: str, name: str, wait: bool = True) -> None:
    from . import agents
    site = site.rstrip("/")
    info = {**agents.machine(), "name": name}
    async with aiohttp.ClientSession(headers=HEADERS) as s:
        async with s.post(f"{site}/api/connections/pair", json=info) as resp:
            data = await resp.json(content_type=None)
        if not data.get("ok"):
            sys.exit(say("no_code", error=data.get("error") or resp.status))
        print(say("code", code=data["code"]), flush=True)
        pending = {"site": site, "pair_id": data["pair_id"], "secret": data["secret"], "name": name, "lang": lang()}
        if not wait:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(PENDING, "w", encoding="utf-8") as f:
                json.dump(pending, f)
            if os.name != "nt":
                os.chmod(PENDING, 0o600)
            return
        if not await await_pair(s, pending):
            sys.exit(say("expired"))
        print(say("paired", name=name))


async def await_pair(s: aiohttp.ClientSession, pending: dict) -> bool:
    while True:
        await asyncio.sleep(3)
        try:
            async with s.post(f"{pending['site']}/api/connections/pair/poll",
                              json={"pair_id": pending["pair_id"], "secret": pending["secret"]}) as resp:
                state = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            continue
        if state.get("state") == "done":
            cfg = load()
            cfg.update(site=pending["site"], machine_id=state["machine_id"], token=state["token"], name=pending["name"],
                       lang=pending.get("lang") or lang())
            cfg.setdefault("roots", DEFAULT_ROOTS)
            cfg.setdefault("folders", [])
            save(cfg)
            return True
        if state.get("state") != "pending":
            return False


async def finish_pending() -> bool:
    try:
        with open(PENDING, encoding="utf-8") as f:
            pending = json.load(f)
    except (OSError, ValueError):
        return False
    async with aiohttp.ClientSession(headers=HEADERS) as s:
        ok = await await_pair(s, pending)
    try:
        with open(PENDING, encoding="utf-8") as f:
            if json.load(f).get("pair_id") == pending["pair_id"]:
                os.remove(PENDING)
    except (OSError, ValueError):
        pass
    return ok


class Pinned(aiohttp.abc.AbstractResolver):
    def __init__(self, host: str, ip: str):
        self.host, self.ip, self.dns = host, ip, aiohttp.ThreadedResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        if host != self.host:
            return await self.dns.resolve(host, port, family)
        return [{"hostname": host, "host": self.ip, "port": port, "family": socket.AF_INET, "proto": 0,
                 "flags": socket.AI_NUMERICHOST}]

    async def close(self):
        await self.dns.close()


def connector(cfg: dict):
    from urllib.parse import urlparse
    if not cfg.get("resolve"):
        return None
    return aiohttp.TCPConnector(resolver=Pinned(urlparse(cfg["site"]).hostname, cfg["resolve"]))


class Tunnel:
    def _keep_folders(self, folders: list[str]) -> None:
        self.cfg["folders"] = folders
        cfg = load()
        cfg["folders"] = folders
        save(cfg)

    def __init__(self, cfg: dict):
        from . import extension, projects
        extension.load(cfg.get("host_dir"))
        projects.configure(cfg.get("roots") or DEFAULT_ROOTS, cfg.get("folders") or [], save=self._keep_folders)
        from . import server, sessions
        from .sessions import Bridge
        sessions.YUNE_MCP = {"url": cfg["site"].rstrip("/") + "/mcp", "token": f"m.{cfg['machine_id']}.{cfg['token']}",
                             "resolve": cfg.get("resolve") or ""}
        self.cfg = cfg
        self.server = server
        self.bridge = Bridge(CONFIG_DIR)
        self.local_token = secrets.token_hex(24)
        server.TOKEN = self.local_token
        self.base = ""
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self.stop = asyncio.Event()
        self.updating: asyncio.Task | None = None
        self.renew_now = asyncio.Event()
        self.restart = False

    async def start_local(self) -> web.AppRunner:
        runner = web.AppRunner(self.server.make_app(self.bridge), handle_signals=False)
        await runner.setup()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        site = web.SockSite(runner, sock)
        await site.start()
        self.base = f"http://127.0.0.1:{port}"
        from . import sessions
        sessions.LOCAL_BRIDGE = {"url": self.base, "token": self.local_token}
        log.info("local bridge: %s", self.base)
        return runner

    async def run(self) -> None:
        runner = await self.start_local()
        sweeper = asyncio.create_task(self.bridge.sweep())
        recoverer = asyncio.create_task(self.bridge.recover_interrupted())
        from . import awake
        keeper = asyncio.create_task(awake.watch(self.bridge)) if self.cfg.get("keep_awake", True) else None
        renewer: asyncio.Task | None = None
        delay = 2
        url = self.cfg["site"].replace("https://", "wss://").replace("http://", "ws://") + "/api/connections/link"
        headers = {"Authorization": f"Bearer {self.cfg['token']}", "X-Machine": self.cfg["machine_id"]}
        try:
            async with aiohttp.ClientSession(headers={"X-Bridge-Token": self.local_token}) as local:
                while not self.stop.is_set():
                    try:
                        async with aiohttp.ClientSession(connector=connector(self.cfg)) as s:
                            async with s.ws_connect(url, headers=headers, heartbeat=25, max_msg_size=MAX_FRAME,
                                                    compress=15) as ws:
                                self.ws = ws
                                delay = 2
                                from . import agents, runtime, update
                                await ws.send_json({"t": "hello", "machine": {**agents.machine(), "name": self.cfg.get("name")},
                                                    "version": 1, "build": update.BUILD,
                                                    "caps": [] if update.managed() else update.CAPS,
                                                    "runtime": runtime.info()})
                                log.info("connected to %s", self.cfg["site"])
                                from . import sessions as _s, yune_plugin
                                asyncio.create_task(asyncio.to_thread(yune_plugin.sync_global, _s.YUNE_MCP))
                                if renewer is None:
                                    renewer = asyncio.create_task(self.keep_runtime())
                                events = asyncio.create_task(self.forward_events(ws))
                                try:
                                    async for msg in ws:
                                        if msg.type == aiohttp.WSMsgType.TEXT:
                                            req = json.loads(msg.data)
                                            if req.get("t") == "req":
                                                asyncio.create_task(self.handle(local, ws, req))
                                            elif req.get("t") == "update" and not self.updating:
                                                self.updating = asyncio.create_task(self.self_update(
                                                    str(req.get("build") or ""), str(req.get("source") or "")))
                                            elif req.get("t") == "runtime":
                                                self.renew_now.set()
                                        elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                                            break
                                finally:
                                    events.cancel()
                                    self.ws = None
                    except aiohttp.WSServerHandshakeError as e:
                        if e.status in (401, 403):
                            log.error("the site refuses this machine (%s): it was disconnected — pair it again (pair)", e.status)
                            return
                        log.warning("the site answered %s — retry in %s s", e.status, delay)
                    except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                        log.warning("no connection to the site: %s — retry in %s s", e, delay)
                    try:
                        await asyncio.wait_for(self.stop.wait(), delay)
                    except asyncio.TimeoutError:
                        pass
                    delay = min(delay * 2, 60)
        finally:
            if renewer:
                renewer.cancel()
            recoverer.cancel()
            sweeper.cancel()
            if keeper:
                keeper.cancel()
            await self.bridge.shutdown()
            await runner.cleanup()

    async def self_update(self, build: str, source: str = "") -> None:
        from . import update
        try:
            if not build or build == update.BUILD or update.managed():
                return
            if update.pinned() == "github" and source != "github":
                log.warning("the site offers build %s not from GitHub — source is pinned, taking the GitHub release", build)
                source = "github"
            if update.busy(self.bridge):
                await self.send_status("waiting")
                log.info("bridge update to %s — after running turns end", build)
                await update.wait_idle(self.bridge)
            log.info("updating bridge %s → %s (%s)", update.BUILD or "—", build, source or "site")
            timeout = aiohttp.ClientTimeout(total=120, sock_connect=20, sock_read=30)
            if source == "github":
                async with aiohttp.ClientSession(timeout=timeout) as s:
                    files, release = await update.fetch(self.cfg["site"], s, build, "github")
            else:
                async with aiohttp.ClientSession(connector=connector(self.cfg), headers=HEADERS, timeout=timeout) as s:
                    files, release = await update.fetch(self.cfg["site"], s, build, "site")
            if update.busy(self.bridge):
                await self.send_status("waiting")
                await update.wait_idle(self.bridge)
            await update.install(files)
            update.remember(release)
            if source == "github":
                update.pin("github")
            self.restart = True
            self.stop.set()
            if self.ws is not None:
                await self.ws.close()
        except Exception as e:  # noqa: BLE001
            log.exception("bridge update")
            msg = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            await self.send_status("failed", msg[:300])
        finally:
            self.updating = None

    async def keep_runtime(self) -> None:
        from . import runtime, update
        report = runtime.take_report()
        if report and self.ws is not None:
            await self.ws.send_json({"t": "runtime", "state": "done", **report, "to": runtime.info()["openssl"]})
            runtime.drop_report()
        if not update.managed():
            await asyncio.to_thread(runtime.cleanup)
        for pause in itertools.chain((3600, 6 * 3600), itertools.repeat(24 * 3600)):
            self.renew_now.clear()
            if not await asyncio.to_thread(runtime.needed):
                return
            try:
                await self.renew_status("preparing")
                await runtime.prepare()
                await self.renew_status("waiting")
                while update.busy(self.bridge) or self.updating:
                    await asyncio.sleep(update.IDLE_CHECK_SEC)
                log.info("bridge python is ready — restarting")
                self.restart = True
                self.stop.set()
                if self.ws is not None:
                    await self.ws.close()
                return
            except Exception as e:  # noqa: BLE001
                log.exception("bridge python")
                code = e.code if isinstance(e, runtime.RenewError) else "other"
                detail = e.detail if isinstance(e, runtime.RenewError) else f"{type(e).__name__}: {e}"
                await self.renew_status("failed", code, detail)
            try:
                await asyncio.wait_for(self.renew_now.wait(), pause)
            except asyncio.TimeoutError:
                pass

    async def renew_status(self, state: str, error: str = "", detail: str = "") -> None:
        from . import runtime
        runtime.STATE.update(state=state, error=error)
        if self.ws is not None:
            try:
                await self.ws.send_json({"t": "runtime", "state": state, "error": error, "detail": detail[:300]})
            except (ConnectionResetError, RuntimeError, aiohttp.ClientError):
                pass

    async def send_status(self, state: str, error: str = "") -> None:
        if self.ws is not None:
            try:
                await self.ws.send_json({"t": "update", "state": state, **({"error": error} if error else {})})
            except (ConnectionResetError, RuntimeError, aiohttp.ClientError):
                pass

    async def forward_events(self, ws) -> None:
        queue = self.bridge.subscribe()
        try:
            await ws.send_json({"t": "ev", "ev": {"kind": "resync"}})
            while True:
                event = await queue.get()
                await ws.send_str(json.dumps({"t": "ev", "ev": event}, ensure_ascii=False))
        except (ConnectionResetError, aiohttp.ClientError, RuntimeError):
            pass
        finally:
            self.bridge.unsubscribe(queue)

    async def handle(self, local: aiohttp.ClientSession, ws, req: dict) -> None:
        rid, method, path = req.get("id"), str(req.get("method") or "GET"), str(req.get("path") or "/")
        if not path.startswith("/") or path.startswith("/events"):
            await ws.send_json({"t": "res", "id": rid, "status": 400, "json": {"ok": False, "error": "bad path"}})
            return
        kwargs = {}
        if req.get("b64") is not None:
            kwargs["data"] = base64.b64decode(req["b64"])
        elif req.get("json") is not None:
            kwargs["json"] = req["json"]
        try:
            async with local.request(method, self.base + path, timeout=aiohttp.ClientTimeout(total=300), **kwargs) as resp:
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    out = {"t": "res", "id": rid, "status": resp.status, "json": await resp.json(content_type=None)}
                else:
                    out = {"t": "res", "id": rid, "status": resp.status, "mime": ctype,
                           "b64": base64.b64encode(await resp.read()).decode()}
        except Exception as e:  # noqa: BLE001
            out = {"t": "res", "id": rid, "status": 502, "json": {"ok": False, "error": f"bridge: {e}"[:300]}}
        try:
            await ws.send_str(json.dumps(out, ensure_ascii=False))
        except (ConnectionResetError, RuntimeError):
            pass


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="python -m claude_bridge.remote", description="Yune bridge on this machine")
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("pair", help="connect this machine to Yune")
    pp.add_argument("site", help="Yune address, e.g. https://yune.jp")
    pp.add_argument("--name", default=platform.node() or say("computer"), help="machine name shown in Yune")
    pp.add_argument("--no-wait", action="store_true")
    sub.add_parser("run", help="run (keeps the connection to Yune)")
    args = p.parse_args()
    if args.cmd == "pair":
        asyncio.run(pair(args.site, args.name, wait=not args.no_wait))
        return
    cfg = load()
    if not cfg.get("token") and os.path.exists(PENDING):
        if not asyncio.run(finish_pending()):
            sys.exit(say("expired"))
        cfg = load()
    if not cfg.get("token"):
        sys.exit(say("not_paired"))
    tunnel = Tunnel(cfg)
    asyncio.run(tunnel.run())
    if tunnel.restart:
        from . import update
        update.restart()


if __name__ == "__main__":
    main()
