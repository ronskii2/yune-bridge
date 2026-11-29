"""
Plugin «yune» for Claude Code sessions: Yune skills appear in Claude Code as `yune:<name>` and Claude picks them by
description, like its own skills. The plugin is built at session start from the site catalog (MCP method
`yune/skills`, the same key and session headers as the Yune MCP server) and holds only the name, the description and
one line — the text itself is read with the MCP tool `skill`, so every skill has one copy (on the site) and each read is
logged there. Project skills (`p2:name`) become `yune:p2-name`.

No catalog (site offline, old site) — no plugin; the `skill` tool still works.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import shutil
import ssl
import time
from urllib.parse import urlparse

log = logging.getLogger("claude_bridge.yune_plugin")

TIMEOUT = 8
NAME_RE = re.compile(r"^(?:yune:)?([a-z0-9][a-z0-9-]{1,40})$")
PROJECT_RE = re.compile(r"^p(\d{1,9}):([a-z0-9][a-z0-9-]{1,40})$")


def _post(cfg: dict, session_id: str, msg: dict) -> dict | None:
    from .mcp_stdio import _PinnedHTTPS
    u = urlparse(cfg["url"])
    body = json.dumps(msg).encode()
    headers = {"Host": u.netloc, "Content-Type": "application/json", "Accept": "application/json",
               "Content-Length": str(len(body)), "User-Agent": "yune-bridge/1.0",
               "Authorization": f"Bearer {cfg['token']}", "X-Yune-Session": session_id}
    resolve = (cfg.get("resolve") or "").strip()
    if u.scheme == "https":
        conn = (_PinnedHTTPS(u.hostname, u.port, resolve, timeout=TIMEOUT) if resolve else
                http.client.HTTPSConnection(u.hostname, port=u.port, timeout=TIMEOUT, context=ssl.create_default_context()))
    else:
        conn = http.client.HTTPConnection(resolve or u.hostname, port=u.port, timeout=TIMEOUT)
    try:
        conn.request("POST", u.path or "/", body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
    finally:
        conn.close()
    if resp.status != 200:
        return None
    return json.loads(raw)


def catalog(cfg: dict, session_id: str) -> list[dict]:
    try:
        reply = _post(cfg, session_id, {"jsonrpc": "2.0", "id": 1, "method": "yune/skills", "params": {}})
    except (OSError, http.client.HTTPException, ValueError) as e:
        log.info("yune skills catalog: %s", e)
        return []
    skills = ((reply or {}).get("result") or {}).get("skills") or []
    return [s for s in skills if isinstance(s, dict) and s.get("name") and s.get("description")]


def _dir_name(name: str) -> str | None:
    m = PROJECT_RE.match(name)
    if m:
        return f"p{m.group(1)}-{m.group(2)}"
    m = NAME_RE.match(name)
    return m.group(1) if m else None


def _yaml_str(text: str) -> str:
    return json.dumps(" ".join(str(text).split()), ensure_ascii=False)     # JSON string is valid YAML


def build(cfg: dict | None, session_id: str, root: str) -> str | None:
    """Write the plugin for this session to <root>/<session_id>/ and return its path (None — no catalog)."""
    if not cfg or not cfg.get("url"):
        return None
    skills = catalog(cfg, session_id)
    if not skills:
        return None
    try:                                           # заодно — общий каталог для Codex и Antigravity
        sync_global(cfg, [x for x in skills if not PROJECT_RE.match(str(x.get("name")))])
    except OSError as e:
        log.info("yune global skills: %s", e)
    path = os.path.join(root, session_id)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(os.path.join(path, ".claude-plugin"), exist_ok=True)
    with open(os.path.join(path, ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "yune", "version": "1.0.0",
                   "description": "Yune skills: how to do tasks with Yune tools (text via the MCP tool skill)."}, f)
    for s in skills:
        folder = _dir_name(str(s["name"]))
        if not folder:
            continue
        os.makedirs(os.path.join(path, "skills", folder), exist_ok=True)
        with open(os.path.join(path, "skills", folder, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(f"---\nname: {folder}\ndescription: {_yaml_str(s['description'])}\n---\n"
                    f"The text of this skill is on the Yune site: call the MCP tool `skill` with name=\"{s['name']}\" "
                    f"(server `yune`) and follow it. In reports name it in full: {s['name']}.\n")
    return path


# ── global skills for every agent on this machine ─────────────────────────────────────────────────────────────────
# Codex and Antigravity load plugins only from marketplaces, but both read the user's skills folders. The bridge keeps
# stubs of the Yune catalog there (name, description, «text — skill»), refreshed on connect and on every session start;
# only for agents installed here (their folder exists). Ours are marked with MARK and replaced as a whole — the user's
# own skills are never touched.
MARK = ".yune-bridge"
GLOBAL_DIRS = ("~/.codex/skills", "~/.gemini/config/skills", "~/.gemini/skills")
SYNC_EVERY_SEC = 600
_synced_at = -1e9


def _stub(s: dict, folder: str) -> str:
    return (f"---\nname: {s['name']}\ndescription: {_yaml_str(s['description'])}\n---\n"
            f"The text of this skill is on the Yune site: call the MCP tool `skill` with name=\"{s['name']}\" (server "
            f"`yune`) and follow it. In reports name it in full: {s['name']}.\n")


def sync_global(cfg: dict | None, skills: list[dict] | None = None) -> int:
    """Stubs `yune-<name>` in the skills folders of installed agents; returns how many folders were refreshed."""
    if not cfg or not cfg.get("url"):
        return 0
    global _synced_at
    if skills is None:
        if time.monotonic() - _synced_at < SYNC_EVERY_SEC:
            return 0                               # недавно обновляли — не дёргаем сайт на каждый ход
        skills = [s for s in catalog(cfg, "") if not PROJECT_RE.match(str(s.get("name")))]
    if not skills:
        return 0                                   # site offline — keep what is there
    done = 0
    for base in GLOBAL_DIRS:
        root = os.path.expanduser(base)
        if not os.path.isdir(os.path.dirname(root)):
            continue                               # agent is not installed on this machine
        os.makedirs(root, exist_ok=True)
        want = {}
        for s in skills:
            folder = _dir_name(str(s["name"]))
            if folder:
                want["yune-" + folder] = s
        for name in os.listdir(root):              # our stubs that left the catalog
            if name.startswith("yune-") and name not in want and os.path.exists(os.path.join(root, name, MARK)):
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)
        for folder, s in want.items():
            path = os.path.join(root, folder)
            if os.path.isdir(path) and not os.path.exists(os.path.join(path, MARK)):
                continue                           # the user's own folder with that name
            os.makedirs(path, exist_ok=True)
            with open(os.path.join(path, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write(_stub(s, folder))
            open(os.path.join(path, MARK), "w").close()
        done += 1
    _synced_at = time.monotonic()
    return done
