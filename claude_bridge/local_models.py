"""Локальные модели машины для Claude Code и Codex: Ollama и LM Studio, если они запущены.

Оба сервера отдают API, понятный самим CLI: Anthropic Messages (`/v1/messages` — Ollama ≥ 0.14, LM Studio ≥ 0.4.1) для
Claude Code и OpenAI для Codex (у Codex свои провайдеры `ollama` и `lmstudio`, как у `codex --oss --local-provider`).
Поэтому мост ничего не переводит: сессия Claude Code с локальной моделью — тот же Claude Code с ANTHROPIC_BASE_URL на
локальный сервер, Codex — с `-c model_provider=…`. Облачный вход для этого не нужен.

Модель в списке агента — `ollama:<имя>` / `lmstudio:<имя>` (поле local — имя сервера для подписи на сайте). Список —
из самого сервера (Ollama /api/tags, LM Studio /v1/models), обновляется не реже раза в SCAN_TTL: скачанная модель
появляется без перезапуска моста. Сервер не запущен — моделей нет, ошибок нет.

Адреса: Ollama — OLLAMA_HOST (как у самой Ollama) или 127.0.0.1:11434; LM Studio — YUNE_LMSTUDIO_URL или
127.0.0.1:1234. YUNE_LOCAL_MODELS=0 — не искать вовсе.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

import aiohttp

log = logging.getLogger("claude_bridge")

SCAN_TTL = 30
TIMEOUT = 1.5
SKIP = ("embed", "embedding", "rerank", "bge-", "nomic-bert")       # не чат-модели: в меню агента им не место


def _ollama_url() -> str:
    host = (os.environ.get("OLLAMA_HOST") or "127.0.0.1:11434").strip().rstrip("/")
    if "://" not in host:
        host = "http://" + host
    scheme, rest = host.split("://", 1)
    if rest.startswith("0.0.0.0"):                 # слушает все адреса — стучимся на свой
        rest = "127.0.0.1" + rest[len("0.0.0.0"):]
    if ":" not in rest.split("/")[0]:
        rest = rest.split("/")[0] + ":11434" + rest[len(rest.split("/")[0]):]
    return f"{scheme}://{rest}"


def _lmstudio_url() -> str:
    return (os.environ.get("YUNE_LMSTUDIO_URL") or "http://127.0.0.1:1234").strip().rstrip("/")


PROVIDERS = {
    # token — любой непустой: локальные серверы ключ не проверяют, а Claude Code без ключа пошёл бы во вход claude.ai
    "ollama": {"name": "Ollama", "url": _ollama_url, "token": "ollama", "list": "/api/tags"},
    "lmstudio": {"name": "LM Studio", "url": _lmstudio_url, "token": "lmstudio", "list": "/v1/models"},
}
DEFAULT_URL = {"ollama": "http://127.0.0.1:11434", "lmstudio": "http://127.0.0.1:1234"}

_found: dict[str, list[str]] = {}          # провайдер → имена моделей (последний успешный опрос)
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
    """Опросить серверы (не чаще SCAN_TTL) → {провайдер: [модели]}; только те, где модели есть."""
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
    """Найденные серверы — для карточки агента: [{id, name, models}]."""
    return [{"id": pid, "name": PROVIDERS[pid]["name"], "models": len(names)} for pid, names in _found.items()]


def models() -> list[dict]:
    """Модели для списка Claude Code и Codex: {id: «провайдер:имя», name, efforts: [], local: имя сервера}."""
    return [{"id": f"{pid}:{n}", "name": n, "efforts": [], "local": PROVIDERS[pid]["name"]}
            for pid, names in _found.items() for n in names]


def parse(model: str | None) -> tuple[str, str] | None:
    """«ollama:qwen3-coder:30b» → ("ollama", "qwen3-coder:30b"); не локальная модель — None."""
    pid, sep, name = str(model or "").partition(":")
    return (pid, name) if sep and pid in PROVIDERS and name else None


def is_local(model: str | None) -> bool:
    return parse(model) is not None


def provider(model: str | None) -> str:
    """Провайдер модели сессии; облачная — пустая строка (смена провайдера посреди сессии — новый процесс)."""
    p = parse(model)
    return p[0] if p else ""


def claude_env(model: str | None) -> dict[str, str]:
    """Окружение Claude Code для локальной модели: свой адрес API, пустой облачный ключ, та же модель на месте
    Haiku/Sonnet/Opus и субагентов (иначе служебные вызовы Claude Code шли бы к модели, которой на сервере нет)."""
    p = parse(model)
    if not p:
        return {}
    pid, name = p
    return {"ANTHROPIC_BASE_URL": PROVIDERS[pid]["url"](), "ANTHROPIC_AUTH_TOKEN": PROVIDERS[pid]["token"],
            "ANTHROPIC_API_KEY": "", "ANTHROPIC_MODEL": name, "ANTHROPIC_DEFAULT_OPUS_MODEL": name,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": name, "ANTHROPIC_DEFAULT_HAIKU_MODEL": name,
            "CLAUDE_CODE_SUBAGENT_MODEL": name}


def codex_args(model: str | None) -> tuple[list[str], dict[str, str]]:
    """Флаги и окружение хода Codex для локальной модели: встроенный провайдер Codex (как codex --oss --local-provider);
    сервер не на обычном адресе — CODEX_OSS_BASE_URL."""
    p = parse(model)
    if not p:
        return [], {}
    pid, name = p
    env = {}
    url = PROVIDERS[pid]["url"]()
    if url != DEFAULT_URL[pid]:
        env["CODEX_OSS_BASE_URL"] = url + "/v1"
    return ["-c", f'model_provider="{pid}"', "-m", name], env
