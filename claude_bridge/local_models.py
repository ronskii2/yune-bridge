from __future__ import annotations

import asyncio
import logging
import os
import time

import aiohttp

log = logging.getLogger("claude_bridge")

SCAN_TTL = 30
TIMEOUT = 1.5
SKIP = ("embed", "embedding", "rerank", "bge-", "nomic-bert")


def _ollama_url() -> str:
    host = (os.environ.get("OLLAMA_HOST") or "127.0.0.1:11434").strip().rstrip("/")
    if "://" not in host:
        host = "http://" + host
    scheme, rest = host.split("://", 1)
    if rest.startswith("0.0.0.0"):
        rest = "127.0.0.1" + rest[len("0.0.0.0"):]
    if ":" not in rest.split("/")[0]:
        rest = rest.split("/")[0] + ":11434" + rest[len(rest.split("/")[0]):]
    return f"{scheme}://{rest}"


def _lmstudio_url() -> str:
    return (os.environ.get("YUNE_LMSTUDIO_URL") or "http://127.0.0.1:1234").strip().rstrip("/")


PROVIDERS = {
    "ollama": {"name": "Ollama", "url": _ollama_url, "token": "ollama", "list": "/api/tags"},
    "lmstudio": {"name": "LM Studio", "url": _lmstudio_url, "token": "lmstudio", "list": "/v1/models"},
}
DEFAULT_URL = {"ollama": "http://127.0.0.1:11434", "lmstudio": "http://127.0.0.1:1234"}

_found: dict[str, list[str]] = {}
_scanned = 0.0
_lock = asyncio.Lock()


def enabled() -> bool:
    return os.environ.get("YUNE_LOCAL_MODELS", "1") not in ("0", "false", "no", "off")


async def _list(session: aiohttp.ClientSession, pid: str) -> list[str]:
    spec = PROVIDERS[pid]
    try:
        async with session.get(spec["url"]() + spec["list"]) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError):
        return []
    if pid == "ollama":
        names = [str(m.get("name") or m.get("model") or "") for m in (data or {}).get("models") or [] if isinstance(m, dict)]
    else:
        names = [str(m.get("id") or "") for m in (data or {}).get("data") or [] if isinstance(m, dict)]
    return [n for n in names if n and not any(s in n.lower() for s in SKIP)]


async def scan(fresh: bool = False) -> dict[str, list[str]]:
    global _scanned
    if not enabled():
        return {}
    async with _lock:
        if fresh or time.monotonic() - _scanned >= SCAN_TTL:
            timeout = aiohttp.ClientTimeout(total=TIMEOUT)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                lists = await asyncio.gather(*(_list(session, pid) for pid in PROVIDERS))
            found = {pid: names for pid, names in zip(PROVIDERS, lists) if names}
            if found != _found:
                log.info("local models: %s", {pid: len(v) for pid, v in found.items()} or "none")
            _found.clear()
            _found.update(found)
            _scanned = time.monotonic()
    return dict(_found)


def providers() -> list[dict]:
    return [{"id": pid, "name": PROVIDERS[pid]["name"], "models": len(names)} for pid, names in _found.items()]


def models() -> list[dict]:
    return [{"id": f"{pid}:{n}", "name": n, "efforts": [], "local": PROVIDERS[pid]["name"]}
            for pid, names in _found.items() for n in names]


def parse(model: str | None) -> tuple[str, str] | None:
    pid, sep, name = str(model or "").partition(":")
    return (pid, name) if sep and pid in PROVIDERS and name else None


def is_local(model: str | None) -> bool:
    return parse(model) is not None


def provider(model: str | None) -> str:
    p = parse(model)
    return p[0] if p else ""


def claude_env(model: str | None) -> dict[str, str]:
    p = parse(model)
    if not p:
        return {}
    pid, name = p
    return {"ANTHROPIC_BASE_URL": PROVIDERS[pid]["url"](), "ANTHROPIC_AUTH_TOKEN": PROVIDERS[pid]["token"],
            "ANTHROPIC_API_KEY": "", "ANTHROPIC_MODEL": name, "ANTHROPIC_DEFAULT_OPUS_MODEL": name,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": name, "ANTHROPIC_DEFAULT_HAIKU_MODEL": name,
            "CLAUDE_CODE_SUBAGENT_MODEL": name}


def codex_args(model: str | None) -> tuple[list[str], dict[str, str]]:
    p = parse(model)
    if not p:
        return [], {}
    pid, name = p
    env = {}
    url = PROVIDERS[pid]["url"]()
    if url != DEFAULT_URL[pid]:
        env["CODEX_OSS_BASE_URL"] = url + "/v1"
    return ["-c", f'model_provider="{pid}"', "-m", name], env
