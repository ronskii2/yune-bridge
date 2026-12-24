"""Свой Python моста: версия с OpenSSL 3.5+ (постквантовый TLS), одна и та же на всех машинах.

Мост держит связь с Yune тем OpenSSL, с которым собран его Python. На машине он бывает старым (python.org 3.11 — OpenSSL
1.1.1, Ubuntu 24.04 — 3.0), и обновления кода моста этого не меняли. Поэтому мост ставит себе Python сам: сборка
python-build-standalone под процессор машины, адрес и sha256 — здесь, в подписанном релизе.

  needed()        почему Python моста пора заменить ("" — не нужно, None — на этой машине не умеем)
  prepare(cfg)    скачать, сверить хеш, собрать окружение рядом (.venv-next) и проверить его связью с сайтом;
                  работающий мост и сессии не трогает
  swap()          поставить готовое окружение на место .venv — перед самым перезапуском (update.restart)
  cleanup()       после удачного подключения убрать прежнее окружение и старые сборки Python

Не вышло на любом шаге — прежнее окружение цело, мост работает дальше, сайт покажет причину, мост попробует снова.

Замена версии: scripts/bridge/pins.py правит блок pins здесь и в установщиках. Python на Маке — новая программа для
системы: она заново спросит доступ к папкам, поэтому без нужды версию не менять.

Модуль — только стандартная библиотека на верхнем уровне: на Windows окружение меняет отдельный процесс (--swap).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import time

log = logging.getLogger("claude_bridge")

# pins:begin (scripts/bridge/pins.py)
PY_VERSION = "3.13.18"
PY_RELEASE = "20261215"
PY_SHA256 = {
    "aarch64-apple-darwin": "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8",
    "x86_64-apple-darwin": "f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0",
    "x86_64-unknown-linux-gnu": "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7",
    "aarch64-unknown-linux-gnu": "6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d",
    "x86_64-unknown-linux-musl": "f093e613b828749f8c2bfc7eee4196a0bb1f45604f505d98a48ebe1d4d536f1d",
    "aarch64-unknown-linux-musl": "4e693dc43ad086c61369faea8cb04d71fd146bf0b1b886a65f74ad26910046a8",
    "armv7-unknown-linux-gnueabihf": "09432f6361955c30a31d7c2b0444f5c521f521721f1d4b78aa7de35729a6c392",
    "x86_64-pc-windows-msvc": "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932",
    "aarch64-pc-windows-msvc": "5c4f730b340221d5513ca9f6490d85e987b7ea295287534bd03a5b4712e0b6db",
}
# pins:end
PY_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/{release}/"
          "cpython-{version}%2B{release}-{triple}-install_only_stripped.tar.gz")
MIN_OPENSSL = (3, 5)
NEED_DISK = 700 * 1024 * 1024
STEP_SEC = 900

PKG = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(PKG)
VENV, NEXT, OLD = (os.path.join(APP, n) for n in (".venv", ".venv-next", ".venv-old"))
READY = os.path.join(NEXT, "yune-ready.json")
DATA = os.environ.get("CLAUDE_BRIDGE_DATA") or os.path.expanduser("~/.yune-bridge")
REPORT = os.path.join(DATA, "runtime.json")     # что заменили — сайту после перезапуска
WINDOWS = os.name == "nt"

STATE = {"state": "", "error": ""}              # "" | preparing | waiting | failed — видит и проверка безопасности


class RenewError(RuntimeError):
    """code — для текста на сайте: disk | download | hash | pip | probe | other."""
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


# ── что стоит и что нужно ────────────────────────────────────────────────────────────────────────────────────

def _arch() -> str:
    """Процессор машины, а не процесса: Intel-версия Python на Apple Silicon видит себя на x86_64."""
    if platform.system() == "Darwin":
        try:
            out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, timeout=10)
            if out.stdout.strip() == "1":
                return "aarch64"
        except (OSError, subprocess.SubprocessError):
            pass
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or ""
               if WINDOWS else "") or platform.machine()
    return {"amd64": "x86_64", "arm64": "aarch64", "armv7l": "armv7"}.get(machine.lower(), machine.lower())


def triple() -> str:
    system, arch = platform.system(), _arch()
    if system == "Darwin":
        return f"{arch}-apple-darwin"
    if system == "Windows":
        return f"{arch}-pc-windows-msvc"
    if system == "Linux":
        libc = "gnu" if platform.libc_ver()[0] == "glibc" else "musl"
        return f"{arch}-unknown-linux-{libc}{'eabihf' if arch == 'armv7' else ''}"
    return ""


def folder(target: str) -> str:
    return f"python-{PY_VERSION}-{PY_RELEASE}-{target}"


def base_python(name: str) -> str:
    root = os.path.join(APP, name)
    return os.path.join(root, "python.exe") if WINDOWS else os.path.join(root, "bin", "python3")


def venv_python(venv: str, windowless: bool = False) -> str:
    if WINDOWS:
        return os.path.join(venv, "Scripts", "pythonw.exe" if windowless else "python.exe")
    return os.path.join(venv, "bin", "python")


def own(venv: str = VENV) -> str:
    """Имя папки своего Python, на котором стоит окружение ("" — окружение на Python машины)."""
    try:
        with open(os.path.join(venv, "pyvenv.cfg"), encoding="utf-8") as f:
            home = next((line.split("=", 1)[1].strip() for line in f if line.split("=")[0].strip() == "home"), "")
    except OSError:
        return ""
    rel = os.path.relpath(os.path.realpath(home), os.path.realpath(APP)) if home and os.path.splitdrive(home)[0].lower() \
        == os.path.splitdrive(APP)[0].lower() else ""
    first = rel.replace("\\", "/").split("/")[0]
    return first if first.startswith("python-") else ""


def needed() -> str | None:
    from . import update
    target = triple()
    if update.managed() or target not in PY_SHA256 or os.path.realpath(sys.prefix) != os.path.realpath(VENV):
        return None                     # checkout, неизвестная платформа или мост запущен не из своего окружения
    if ssl.OPENSSL_VERSION_INFO[:2] < MIN_OPENSSL:
        return "openssl"
    mine = own()
    if mine and mine != folder(target):
        return "version"                # в релизе — новая сборка Python (исправления безопасности) или другой процессор
    if platform.system() == "Darwin" and _arch() == "aarch64" and platform.machine() == "x86_64":
        return "arch"
    return ""


def info() -> dict:
    return {"python": platform.python_version(), "openssl": ssl.OPENSSL_VERSION, "own": bool(own()),
            "needed": needed(), **STATE}


def _requirements_hash() -> str:
    with open(os.path.join(APP, "requirements.txt"), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def ready() -> bool:
    """Готовое окружение — на нужном Python и с теми же зависимостями, что у моста сейчас (код мог обновиться)."""
    try:
        with open(READY, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("python") == folder(triple()) and data.get("requirements") == _requirements_hash()
    except (OSError, ValueError):
        return False


def clean_env(env) -> None:
    """Путь к сертификатам внутри окружения моста (__init__._ca_bundle) после замены не существует: пусть новый Python
    выберет свой."""
    path = env.get("SSL_CERT_FILE") or ""
    if path and (env.get("YUNE_CA_BUNDLE") == path or os.path.realpath(path).startswith(os.path.realpath(VENV) + os.sep)):
        env.pop("SSL_CERT_FILE", None)
    env.pop("YUNE_CA_BUNDLE", None)


# ── подготовка: рядом с работающим мостом ─────────────────────────────────────────────────────────────────────

async def _step(code: str, *cmd: str) -> str:
    env = dict(os.environ)
    clean_env(env)
    for key in ("PYTHONHOME", "PYTHONPATH", "__PYVENV_LAUNCHER__"):
        env.pop(key, None)
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=APP, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), STEP_SEC)
    except BaseException as e:
        if proc.returncode is None:
            proc.kill()
        if isinstance(e, asyncio.TimeoutError):
            raise RenewError(code, "timeout") from e
        raise
    text = out.decode(errors="replace").strip()
    if proc.returncode:
        raise RenewError(code, text[-300:] or f"exit {proc.returncode}")
    return text


async def _download(url: str, path: str, sha256: str) -> None:
    import aiohttp
    h = hashlib.sha256()
    try:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60)
        async with aiohttp.ClientSession(timeout=timeout) as s, s.get(url) as resp:
            if resp.status != 200:
                raise RenewError("download", f"HTTP {resp.status}")
            with open(path, "wb") as f:
                async for chunk in resp.content.iter_chunked(1 << 18):
                    h.update(chunk)
                    f.write(chunk)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        raise RenewError("download", f"{type(e).__name__}: {e}"[:200]) from e
    if h.hexdigest() != sha256:
        raise RenewError("hash", h.hexdigest()[:16])


def _unpack(archive: str, name: str) -> None:
    """Архив сверен по хешу из подписанного релиза; внутри одна папка python/."""
    tmp = os.path.join(APP, name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(tmp, **({"filter": "tar"} if hasattr(tarfile, "tar_filter") else {}))
    dst = os.path.join(APP, name)
    shutil.rmtree(dst, ignore_errors=True)
    os.rename(os.path.join(tmp, "python"), dst)
    shutil.rmtree(tmp, ignore_errors=True)


async def prepare() -> None:
    """Собрать и проверить новое окружение в .venv-next. Ошибка — RenewError, работающее окружение не тронуто."""
    if ready():
        return
    target = triple()
    name = folder(target)
    if shutil.disk_usage(APP).free < NEED_DISK:
        raise RenewError("disk")
    await asyncio.to_thread(shutil.rmtree, NEXT, True)
    if not os.path.isfile(base_python(name)):
        archive = os.path.join(APP, name + ".tar.gz")
        try:
            await _download(PY_URL.format(release=PY_RELEASE, version=PY_VERSION, triple=target), archive, PY_SHA256[target])
            await asyncio.to_thread(_unpack, archive, name)
        finally:
            if os.path.exists(archive):
                os.remove(archive)
    wanted = _requirements_hash()
    await _step("other", base_python(name), "-m", "venv", NEXT)
    py = venv_python(NEXT)
    from . import update
    install = [py, "-m", "pip", "install", "-q", "--disable-pip-version-check"]
    tail = ["-r", os.path.join(APP, "requirements.txt")]
    try:
        await _step("pip", *install, *update.PYPI, *tail)
    except RenewError:
        await _step("pip", *install, *tail)          # своё зеркало или прокси из настроек pip человека
    # новый Python сам открывает соединение с сайтом: OpenSSL, сертификаты, модули моста — всё, что нужно после замены
    await _step("probe", py, "-m", "claude_bridge.runtime", "--probe")
    with open(READY, "w", encoding="utf-8") as f:
        json.dump({"python": name, "requirements": wanted}, f)


async def _probe() -> None:
    import aiohttp

    from . import remote, server, sessions  # noqa: F401 — модули и их зависимости импортируются
    if ssl.OPENSSL_VERSION_INFO[:2] < MIN_OPENSSL:
        sys.exit(f"OpenSSL is {ssl.OPENSSL_VERSION}")
    cfg = remote.load()
    if cfg.get("site"):
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(connector=remote.connector(cfg), timeout=timeout) as s:
            async with s.get(cfg["site"].rstrip("/") + "/healthz", allow_redirects=False):
                pass                    # важен TLS: сертификат проверен, ответ пришёл; код ответа — любой


# ── замена ───────────────────────────────────────────────────────────────────────────────────────────────────

def _remember() -> None:
    os.makedirs(DATA, exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump({"from": ssl.OPENSSL_VERSION, "from_info": list(ssl.OPENSSL_VERSION_INFO[:2]),
                   "from_python": platform.python_version(), "at": time.time()}, f)


def _place() -> None:
    shutil.rmtree(OLD, ignore_errors=True)
    os.rename(VENV, OLD)
    try:
        os.rename(NEXT, VENV)
    except OSError:
        os.rename(OLD, VENV)
        raise


def swap() -> bool:
    """Перед перезапуском, когда мост уже всё закрыл. Mac и Linux — сразу; Windows — False: работающий python.exe не
    переименовать, это сделает отдельный процесс (swap_later)."""
    if WINDOWS or not ready():
        return False
    try:
        _place()
    except OSError as e:
        log.warning("bridge python: swap failed: %s", e)
        return False
    _remember()
    clean_env(os.environ)
    log.info("bridge python replaced: %s → %s", ssl.OPENSSL_VERSION, own())
    return True


def swap_later() -> bool:
    """Windows: процесс на новом Python дождётся выхода моста, заменит окружение и запустит мост."""
    if not WINDOWS or not ready():
        return False
    _remember()
    env = dict(os.environ)
    clean_env(env)
    exe = os.path.join(APP, folder(triple()), "pythonw.exe")
    subprocess.Popen([exe, "-I", os.path.abspath(__file__), "--swap"], cwd=APP, env=env, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    return True


def _swap_windows() -> None:
    placed = False
    for _ in range(120):                # файлы окружения заняты, пока старый мост и его дети не вышли
        try:
            _place()
            placed = True
            break
        except OSError:
            time.sleep(1)
    if not placed and os.path.exists(REPORT):
        os.remove(REPORT)
    subprocess.Popen([venv_python(VENV, windowless=True), "-m", "claude_bridge.remote", "run"], cwd=APP, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def take_report() -> dict | None:
    """Замена, о которой сайт ещё не знает: {"from", "from_info", "from_python"}. Отправили — drop_report()."""
    try:
        with open(REPORT, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def drop_report() -> None:
    try:
        os.remove(REPORT)
    except OSError:
        pass


def cleanup() -> None:
    """Мост на новом окружении подключился — прежнее и старые сборки Python больше не нужны. Только то, что ставили сами."""
    keep = {own(), folder(triple())}
    shutil.rmtree(OLD, ignore_errors=True)
    for name in os.listdir(APP):
        if name.startswith("python-") and name not in keep and os.path.isdir(os.path.join(APP, name)):
            shutil.rmtree(os.path.join(APP, name), ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        asyncio.run(_probe())
        print("ok", ssl.OPENSSL_VERSION)
    elif sys.argv[1:] == ["--swap"] and WINDOWS:
        _swap_windows()
    else:
        print(json.dumps(info(), ensure_ascii=False, indent=2))
