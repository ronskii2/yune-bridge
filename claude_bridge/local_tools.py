"""Direct local file, search, git, skill discovery, and shell tools for the bridge.

Exposed as HTTP endpoints (/fs/*) so a remote AI agent can inspect code, edit files,
run tests/linters, read user instructions/skills (CLAUDE.md, AGENTS.md, SKILL.md),
and transfer files on the connected machine without requiring an external CLI harness.
"""
from __future__ import annotations

import asyncio
import codecs
import difflib
import fnmatch
import glob as globlib
import mimetypes
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time

from . import projects

HOME = os.path.realpath(os.path.expanduser("~"))
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "dist", "build", "out", "target", "vendor", "coverage", ".next", ".nuxt",
    ".cache", "Pods", "DerivedData", "site-packages", "Library", "AppData", ".Trash",
})
READ_MAX_BYTES = 32 * 1024
DIFF_MAX_BYTES = 8 * 1024
GREP_MAX_BYTES = 24 * 1024
EXEC_MAX_BYTES = 24 * 1024
GIT_MAX_BYTES = 24 * 1024
TRANSFER_MAX_BYTES = 25 * 1024 * 1024
GLOB_MAX_WALK = 40_000
GREP_MAX_FILE = 1024 * 1024
EXEC_DEFAULT_TIMEOUT = 60
EXEC_MAX_TIMEOUT = 300
INSTRUCTIONS_TOTAL_MAX = 16 * 1024

# Sensitive credential locations blocked from blind file-tool access
_SENSITIVE_PARTS = (
    os.sep + ".ssh" + os.sep + "id_",
    os.sep + ".gnupg" + os.sep,
    os.sep + ".aws" + os.sep + "credentials",
)

INSTRUCTION_NAMES = (
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    "GEMINI.md",
    ".cursorrules",
    os.path.join(".claude", "CLAUDE.md"),
    os.path.join(".github", "copilot-instructions.md"),
)


class ToolPathError(ValueError):
    """Invalid, missing, or disallowed path."""


def _under(path: str, base: str) -> bool:
    base_clean = base.rstrip(os.sep) or os.sep
    if base_clean == os.sep:
        return path.startswith(os.sep)
    return path == base_clean or path.startswith(base_clean + os.sep)


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit * 2 // 3
    tail = limit - head
    dropped = len(text) - limit
    return f"{text[:head]}\n\n...[{dropped} chars omitted]...\n\n{text[-tail:]}", True


def _short(path: str, root: str) -> str:
    try:
        if _under(path, root):
            rel = os.path.relpath(path, root)
            return "." if rel == "." else rel
    except ValueError:
        pass
    if _under(path, HOME):
        return "~" + path[len(HOME):]
    return path


def resolve_project(project: str | None) -> tuple[str, bool]:
    """Return (realpath, whole_machine) for a project id/path."""
    key = (project or "").strip()
    if not key or key == "server":
        card = projects.home_card()
        return os.path.realpath(card["path"]), True
    card = projects.resolve(key)
    if not card:
        raise ToolPathError(f"unknown project: {key}")
    real = os.path.realpath(card["path"])
    if not os.path.isdir(real):
        raise ToolPathError(f"project directory does not exist: {real}")
    return real, card.get("id") == "server"


def _allowed_bases(root: str, whole_machine: bool) -> list[str]:
    bases = [root]
    if whole_machine:
        if HOME not in bases:
            bases.append(HOME)
        for tmp in ("/tmp", tempfile.gettempdir()):
            if os.path.exists(tmp):
                rt = os.path.realpath(tmp)
                if rt not in bases:
                    bases.append(rt)
    return bases


def _check_sensitive(real: str) -> None:
    for part in _SENSITIVE_PARTS:
        if part in real:
            raise ToolPathError("access to sensitive credential file is blocked")


_SKILL_READ_BASES = tuple(os.path.realpath(p) for p in (
    os.path.join(HOME, ".claude", "skills"),
    os.path.join(HOME, ".agents", "skills"),
    os.path.join(HOME, ".gemini", "skills"),
    os.path.join(HOME, ".codex", "skills"),
    os.path.join(HOME, ".yune-bridge", "skills"),
))
_GLOBAL_RULE_FILES = frozenset(os.path.realpath(p) for p in (
    os.path.join(HOME, ".claude", "CLAUDE.md"),
    os.path.join(HOME, ".codex", "AGENTS.md"),
    os.path.join(HOME, ".gemini", "GEMINI.md"),
    os.path.join(HOME, ".yune-bridge", "AGENTS.md"),
))


def _is_readable_skill_or_rule(real: str) -> bool:
    if real in _GLOBAL_RULE_FILES:
        return True
    return any(_under(real, base) for base in _SKILL_READ_BASES)


def resolve_path(root: str, raw: str, *, whole_machine: bool = False, allow_missing: bool = False,
                 allow_skills: bool = False) -> str:
    """Resolve raw path safely inside allowed project root (or HOME when whole_machine=True)."""
    text = (raw or "").strip()
    if not text or len(text) > 4096 or "\0" in text:
        raise ToolPathError("invalid or empty path")
    expanded = os.path.expanduser(text)
    candidate = expanded if os.path.isabs(expanded) else os.path.join(root, expanded)
    real = os.path.realpath(candidate)
    bases = _allowed_bases(root, whole_machine)
    in_base = any(_under(real, base) for base in bases)
    if not in_base and not (allow_skills and _is_readable_skill_or_rule(real)):
        raise ToolPathError("path is outside allowed project directory")
    _check_sensitive(real)
    if not allow_missing and not os.path.exists(real):
        raise ToolPathError(f"path not found: {raw}")
    return real


def _is_binary(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            chunk = f.read(4096)
        return b"\0" in chunk
    except OSError:
        return False


def _atomic_write(path: str, data: bytes) -> None:
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    mode = None
    if os.path.exists(path):
        try:
            mode = os.stat(path).st_mode & 0o777
        except OSError:
            mode = None
    fd, tmp = tempfile.mkstemp(prefix=".yune-tmp-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── file tools ────────────────────────────────────────────────────────────────────────────────────────────────

def fs_read(project: str, path: str, offset: int = 1, limit: int = 250) -> dict:
    root, whole = resolve_project(project)
    real = resolve_path(root, path, whole_machine=whole, allow_skills=True)
    if os.path.isdir(real):
        entries = sorted(os.listdir(real))
        shown = entries[:200]
        lines = [e + ("/" if os.path.isdir(os.path.join(real, e)) else "") for e in shown]
        return {"ok": True, "kind": "dir", "path": _short(real, root), "total": len(entries),
                "truncated": len(entries) > len(shown), "entries": lines}
    size = os.path.getsize(real)
    mime = mimetypes.guess_type(real)[0] or "application/octet-stream"
    if _is_binary(real):
        return {"ok": True, "kind": "binary", "path": _short(real, root), "size": size, "mime": mime}
    offset = max(1, int(offset or 1))
    limit = max(1, min(1000, int(limit or 250)))
    out_lines: list[str] = []
    total_lines = 0
    bytes_used = 0
    truncated = False
    shown_to = offset - 1
    with open(real, "r", encoding="utf-8", errors="replace") as f:
        for idx, line in enumerate(f, 1):
            total_lines = idx
            if idx < offset:
                continue
            if len(out_lines) >= limit:
                truncated = True
                continue
            clean = line.rstrip("\r\n")
            if len(clean) > 2000:
                clean = clean[:2000] + "...[line clipped]"
            formatted = f"{idx}: {clean}"
            if bytes_used + len(formatted) + 1 > READ_MAX_BYTES and out_lines:
                truncated = True
                continue
            out_lines.append(formatted)
            bytes_used += len(formatted) + 1
            shown_to = idx
    return {
        "ok": True, "kind": "text", "path": _short(real, root), "size": size,
        "total_lines": total_lines, "from_line": offset, "to_line": shown_to,
        "truncated": truncated, "content": "\n".join(out_lines),
    }


def fs_edit(project: str, path: str, old_string: str, new_string: str, replace_all: bool = False) -> dict:
    root, whole = resolve_project(project)
    real = resolve_path(root, path, whole_machine=whole)
    if os.path.isdir(real):
        raise ToolPathError("cannot edit a directory")
    if not old_string:
        raise ToolPathError("old_string must not be empty")
    if old_string == new_string:
        raise ToolPathError("old_string and new_string are identical")
    if _is_binary(real):
        raise ToolPathError("cannot edit binary file")
    with open(real, "r", encoding="utf-8", errors="replace") as f:
        before = f.read()
    count = before.count(old_string)
    if count == 0:
        raise ToolPathError("old_string not found in file; read the file first and match exact text/indentation")
    if count > 1 and not replace_all:
        raise ToolPathError(f"old_string matched {count} times; provide more surrounding context or set replace_all=true")
    after = before.replace(old_string, new_string) if replace_all else before.replace(old_string, new_string, 1)
    _atomic_write(real, after.encode("utf-8"))
    rel = _short(real, root)
    diff_lines = list(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{rel}", tofile=f"b/{rel}", n=2,
    ))
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    diff_text, _ = _clip("".join(diff_lines), DIFF_MAX_BYTES)
    return {"ok": True, "path": rel, "replacements": count if replace_all else 1,
            "added": added, "removed": removed, "diff": diff_text}


def fs_write(project: str, path: str, content: str) -> dict:
    root, whole = resolve_project(project)
    real = resolve_path(root, path, whole_machine=whole, allow_missing=True)
    if os.path.isdir(real):
        raise ToolPathError("target path is a directory")
    existed = os.path.isfile(real)
    before = ""
    if existed and os.path.getsize(real) <= 200_000 and not _is_binary(real):
        try:
            with open(real, "r", encoding="utf-8", errors="replace") as f:
                before = f.read()
        except OSError:
            before = ""
    raw = content.encode("utf-8")
    _atomic_write(real, raw)
    rel = _short(real, root)
    diff_text = ""
    if existed and before:
        diff_lines = list(difflib.unified_diff(
            before.splitlines(keepends=True), content.splitlines(keepends=True),
            fromfile=f"a/{rel}", tofile=f"b/{rel}", n=2,
        ))
        diff_text, _ = _clip("".join(diff_lines), DIFF_MAX_BYTES)
    return {"ok": True, "path": rel, "bytes": len(raw), "lines": content.count("\n") + (1 if content else 0),
            "created": not existed, "diff": diff_text}


def _match_glob(rel: str, name: str, pattern: str) -> bool:
    pat = pattern.replace("\\", "/").lstrip("./")
    rel_posix = rel.replace("\\", "/")
    if "/" not in pat:
        return fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(name.lower(), pat.lower())
    if pat.startswith("**/"):
        tail = pat[3:]
        if fnmatch.fnmatch(rel_posix, tail) or fnmatch.fnmatch(name, tail):
            return True
    return fnmatch.fnmatch(rel_posix, pat)


def fs_glob(project: str, pattern: str, path: str = "", limit: int = 100) -> dict:
    root, whole = resolve_project(project)
    base = resolve_path(root, path, whole_machine=whole) if (path or "").strip() else root
    if not os.path.isdir(base):
        raise ToolPathError("search path is not a directory")
    pat = (pattern or "*").strip()
    limit = max(1, min(300, int(limit or 100)))
    matches: list[tuple[float, str]] = []
    seen = 0
    truncated = False
    stack = [base]
    while stack:
        cur = stack.pop()
        try:
            entries = list(os.scandir(cur))
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > GLOB_MAX_WALK:
                truncated = True
                stack.clear()
                break
            name = entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if name in SKIP_DIRS:
                        continue
                    stack.append(entry.path)
                    continue
                rel = os.path.relpath(entry.path, root)
                if _match_glob(rel, name, pat):
                    try:
                        mt = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        mt = 0.0
                    matches.append((mt, rel))
            except OSError:
                continue
    matches.sort(key=lambda item: (-item[0], item[1]))
    if len(matches) > limit:
        truncated = True
    files = [rel for _, rel in matches[:limit]]
    return {"ok": True, "root": _short(base, root), "pattern": pat, "count": len(matches),
            "truncated": truncated, "files": files}


def fs_grep(project: str, pattern: str, path: str = "", glob_pat: str = "",
            ignore_case: bool = False, context: int = 0, limit: int = 80) -> dict:
    root, whole = resolve_project(project)
    base = resolve_path(root, path, whole_machine=whole) if (path or "").strip() else root
    pat = (pattern or "").strip()
    if not pat:
        raise ToolPathError("empty grep pattern")
    limit = max(1, min(200, int(limit or 80)))
    context = max(0, min(5, int(context or 0)))

    rg = shutil.which("rg")
    if rg:
        argv = [rg, "--no-heading", "--line-number", "--color=never", "--max-filesize", "2M", "--max-count", "20"]
        if ignore_case:
            argv.append("-i")
        if context:
            argv += ["-C", str(context)]
        if (glob_pat or "").strip():
            argv += ["-g", glob_pat.strip()]
        argv += ["--", pat, base]
        try:
            res = subprocess.run(argv, capture_output=True, text=True, timeout=15, cwd=root, errors="replace")
            if res.returncode in (0, 1):
                raw_lines = res.stdout.splitlines()
                out_lines = []
                prefix = root.rstrip(os.sep) + os.sep
                for ln in raw_lines[:limit * (1 + context * 2)]:
                    if ln.startswith(prefix):
                        ln = ln[len(prefix):]
                    out_lines.append(ln)
                text, clipped = _clip("\n".join(out_lines), GREP_MAX_BYTES)
                return {"ok": True, "engine": "rg", "matches": len(raw_lines),
                        "truncated": clipped or len(raw_lines) > len(out_lines), "output": text}
        except (OSError, subprocess.SubprocessError):
            pass

    # Pure-Python fallback when ripgrep is not installed
    flags = re.IGNORECASE if ignore_case else 0
    try:
        rx = re.compile(pat, flags)
    except re.error as e:
        raise ToolPathError(f"invalid regex: {e}") from None

    out_lines: list[str] = []
    hits = 0
    truncated = False
    targets: list[str] = []
    if os.path.isfile(base):
        targets.append(base)
    else:
        seen = 0
        stack = [base]
        while stack:
            cur = stack.pop()
            try:
                entries = list(os.scandir(cur))
            except OSError:
                continue
            for entry in entries:
                seen += 1
                if seen > GLOB_MAX_WALK:
                    truncated = True
                    stack.clear()
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in SKIP_DIRS:
                            stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        rel = os.path.relpath(entry.path, root)
                        if glob_pat and not _match_glob(rel, entry.name, glob_pat):
                            continue
                        if entry.stat(follow_symlinks=False).st_size <= GREP_MAX_FILE:
                            targets.append(entry.path)
                except OSError:
                    continue

    for fp in targets:
        if hits >= limit:
            truncated = True
            break
        if _is_binary(fp):
            continue
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        rel = _short(fp, root)
        file_hits = 0
        for i, line in enumerate(lines):
            if rx.search(line):
                hits += 1
                file_hits += 1
                lo = max(0, i - context)
                hi = min(len(lines), i + context + 1)
                for j in range(lo, hi):
                    sep = ":" if j == i else "-"
                    out_lines.append(f"{rel}{sep}{j + 1}{sep}{lines[j][:400]}")
                if hits >= limit or file_hits >= 20:
                    break
    text, clipped = _clip("\n".join(out_lines), GREP_MAX_BYTES)
    return {"ok": True, "engine": "python", "matches": hits, "truncated": truncated or clipped, "output": text}


# ── read-only git inspection ──────────────────────────────────────────────────────────────────────────────────

def fs_git(project: str, op: str, args: str = "") -> dict:
    root, _ = resolve_project(project)
    op = (op or "status").strip().lower()
    extra: list[str] = []
    if (args or "").strip():
        try:
            tokens = shlex.split(args.strip())
        except ValueError as e:
            raise ToolPathError(f"bad args: {e}") from None
        # Allow safe read-only flags / paths / refs (block command options that execute external helpers)
        for tok in tokens[:8]:
            if tok.startswith(("--ext-diff", "--textconv", "-c", "--exec", "--upload-pack", "--receive-pack")):
                raise ToolPathError(f"disallowed git flag: {tok}")
            extra.append(tok)
    if op == "status":
        cmd = ["git", "-C", root, "status", "--short", "--branch", *extra]
    elif op == "diff":
        cmd = ["git", "-C", root, "diff", "--no-ext-diff", *extra]
    elif op == "log":
        cmd = ["git", "-C", root, "log", "-n", "20", "--oneline", "--decorate", *extra]
    elif op == "branch":
        cmd = ["git", "-C", root, "branch", "-a", "--sort=-committerdate", *extra]
    else:
        raise ToolPathError("op must be one of: status, diff, log, branch")
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10, errors="replace")
    except FileNotFoundError:
        raise ToolPathError("git is not installed on this machine") from None
    except subprocess.TimeoutExpired:
        raise ToolPathError("git timed out") from None
    raw = (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()
    out, truncated = _clip(raw, GIT_MAX_BYTES)
    return {"ok": res.returncode == 0, "code": res.returncode, "op": op, "truncated": truncated, "output": out}


# ── user instructions & skills discovery (CLAUDE.md, AGENTS.md, SKILL.md) ────────────────────────────────────

def _parse_skill_meta(path: str) -> tuple[str, str]:
    try:
        text = open(path, encoding="utf-8", errors="replace").read(8192)
    except OSError:
        return os.path.basename(os.path.dirname(path)), ""
    m = re.match(r"(?s)^---\s*\n(.*?)\n---", text)
    head = m.group(1) if m else ""
    name_m = re.search(r"(?m)^name:\s*(.+)$", head)
    desc_m = re.search(r"(?ms)^description:\s*(.+?)(?=^\w[\w-]*:|\Z)", head)
    name = (name_m.group(1).strip().strip("\"'") if name_m else os.path.basename(os.path.dirname(path)))
    desc = " ".join((desc_m.group(1).strip().strip("\"'") if desc_m else "").split())[:260]
    return name, desc


def fs_skills(project: str) -> dict:
    """Discover project/user instruction files (CLAUDE.md, AGENTS.md, ...) and SKILL.md catalogs."""
    root, _ = resolve_project(project)
    seen_inst: set[str] = set()
    instructions: list[dict] = []
    budget = INSTRUCTIONS_TOTAL_MAX

    def add_inst(fp: str, scope: str) -> None:
        nonlocal budget
        real = os.path.realpath(fp)
        if real in seen_inst or not os.path.isfile(real):
            return
        seen_inst.add(real)
        try:
            text = open(real, encoding="utf-8", errors="replace").read(200_000)
        except OSError:
            return
        size = len(text)
        preview = ""
        if budget > 0:
            take = min(size, budget, 6000)
            preview = text[:take]
            if take < size:
                preview += f"\n...[truncated, {size} chars total — use machine_read for full file]"
            budget -= take
        instructions.append({"path": _short(real, root), "abs_path": real, "scope": scope,
                             "size": size, "content": preview})

    # Project + ancestor instruction files up to HOME
    cur = root
    chain: list[str] = []
    while True:
        chain.append(cur)
        parent = os.path.dirname(cur)
        if not parent or parent == cur or not _under(cur, HOME):
            break
        cur = parent
    for d in reversed(chain):
        scope = "project" if d == root else "parent"
        for name in INSTRUCTION_NAMES:
            add_inst(os.path.join(d, name), scope)

    # Global user instruction files
    for global_fp in (
        os.path.join(HOME, ".claude", "CLAUDE.md"),
        os.path.join(HOME, ".codex", "AGENTS.md"),
        os.path.join(HOME, ".gemini", "GEMINI.md"),
        os.path.join(HOME, ".yune-bridge", "AGENTS.md"),
    ):
        add_inst(global_fp, "user")

    # Skills: project-level first, then user-level across common harness directories
    skill_globs = [
        ("project", os.path.join(root, ".claude", "skills", "*", "SKILL.md")),
        ("project", os.path.join(root, ".agents", "skills", "*", "SKILL.md")),
        ("project", os.path.join(root, ".gemini", "skills", "*", "SKILL.md")),
        ("project", os.path.join(root, "skills", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".claude", "skills", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".claude", "skills", "synced", "*", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".agents", "skills", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".gemini", "skills", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".codex", "skills", "*", "SKILL.md")),
        ("user", os.path.join(HOME, ".yune-bridge", "skills", "*", "SKILL.md")),
    ]
    seen_skills: set[str] = set()
    skills: list[dict] = []
    for scope, pattern in skill_globs:
        for fp in sorted(globlib.glob(pattern)):
            real = os.path.realpath(fp)
            if real in seen_skills or not os.path.isfile(real):
                continue
            seen_skills.add(real)
            name, desc = _parse_skill_meta(real)
            skills.append({"name": name, "description": desc, "scope": scope,
                           "path": _short(real, root), "abs_path": real})
    return {"ok": True, "project": _short(root, root), "instructions": instructions, "skills": skills[:120]}


# ── direct shell execution (no external agent process required) ──────────────────────────────────────────────

def _shell_argv(cmd: str) -> list[str]:
    if os.name == "nt":
        return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + cmd]
    sh = os.environ.get("SHELL")
    if not sh:
        try:
            import pwd
            sh = pwd.getpwuid(os.getuid()).pw_shell
        except Exception:  # noqa: BLE001
            sh = None
    return [sh or "/bin/sh", "-lc", cmd]


def _kill_proc(proc: asyncio.subprocess.Process) -> None:
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass


async def fs_exec(project: str, cmd: str, timeout: int = EXEC_DEFAULT_TIMEOUT) -> dict:
    root, _ = resolve_project(project)
    cmd = (cmd or "").strip()
    if not cmd:
        raise ToolPathError("empty command")
    if len(cmd) > 8000:
        raise ToolPathError("command is too long (max 8000 chars)")
    timeout = max(1, min(EXEC_MAX_TIMEOUT, int(timeout or EXEC_DEFAULT_TIMEOUT)))
    t0 = time.monotonic()
    kwargs: dict = {"cwd": root, "stdin": asyncio.subprocess.DEVNULL,
                    "stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.STDOUT}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(*_shell_argv(cmd), **kwargs)
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    chunks: list[str] = []
    size = 0
    timed_out = False

    async def reader() -> None:
        nonlocal size
        assert proc.stdout is not None
        while True:
            buf = await proc.stdout.read(8192)
            if not buf:
                break
            text = dec.decode(buf)
            # Keep bounded memory (up to 4x EXEC_MAX_BYTES so head+tail clip keeps recent output)
            chunks.append(text)
            size += len(text)
            while size > EXEC_MAX_BYTES * 4 and len(chunks) > 2:
                dropped = chunks.pop(1)
                size -= len(dropped)
        tail = dec.decode(b"", final=True)
        if tail:
            chunks.append(tail)

    try:
        await asyncio.wait_for(asyncio.gather(reader(), proc.wait()), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        _kill_proc(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            try:
                if os.name == "nt":
                    proc.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    raw = "".join(chunks)
    out, truncated = _clip(raw, EXEC_MAX_BYTES)
    code = proc.returncode if not timed_out else -1
    return {"ok": (code == 0 and not timed_out), "code": code, "timed_out": timed_out,
            "elapsed_ms": int((time.monotonic() - t0) * 1000), "truncated": truncated, "output": out}


# ── file transfer ────────────────────────────────────────────────────────────────────────────────────────────

def fs_get_file(project: str, path: str) -> tuple[bytes, str, str]:
    root, whole = resolve_project(project)
    real = resolve_path(root, path, whole_machine=whole)
    if not os.path.isfile(real):
        raise ToolPathError("target is not a file")
    size = os.path.getsize(real)
    if size > TRANSFER_MAX_BYTES:
        raise ToolPathError(f"file is too large ({size} bytes, limit {TRANSFER_MAX_BYTES})")
    with open(real, "rb") as f:
        data = f.read()
    mime = mimetypes.guess_type(real)[0] or "application/octet-stream"
    return data, os.path.basename(real), mime


def fs_put_file(project: str, path: str, data: bytes) -> dict:
    root, whole = resolve_project(project)
    if len(data) > TRANSFER_MAX_BYTES:
        raise ToolPathError(f"file is too large ({len(data)} bytes, limit {TRANSFER_MAX_BYTES})")
    real = resolve_path(root, path, whole_machine=whole, allow_missing=True)
    if os.path.isdir(real):
        raise ToolPathError("target path is a directory")
    _atomic_write(real, data)
    return {"ok": True, "path": _short(real, root), "bytes": len(data)}


# ── session workspace: git changes, file browser, quick terminal ───────────────────────────────────────────────

WS_DIFF_MAX_BYTES = 96 * 1024
WS_DIFF_MAX_LINES = 1800
WS_FILE_MAX_LINES = 500
WS_FILES_MAX = 300
WS_SEARCH_MAX = 80
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _ws_root(cwd: str) -> str:
    real = os.path.realpath(os.path.expanduser(cwd or ""))
    if not real or not os.path.isdir(real):
        raise ToolPathError("workspace folder not found")
    return real


def _ws_resolve(cwd: str, rel_path: str, *, allow_dir: bool = False) -> tuple[str, str]:
    root = _ws_root(cwd)
    rel = (rel_path or "").strip().replace("\\", "/")
    if not rel or rel == ".":
        if not allow_dir:
            raise ToolPathError("empty path")
        return root, ""
    if os.path.isabs(rel):
        raise ToolPathError("path must be relative to workspace")
    real = os.path.realpath(os.path.join(root, rel))
    if not _under(real, root):
        raise ToolPathError("path escapes workspace")
    for part in _SENSITIVE_PARTS:
        if part in real:
            raise ToolPathError("access to sensitive path is blocked")
    norm = os.path.relpath(real, root).replace("\\", "/")
    return real, "" if norm == "." else norm


def _git_run(cwd: str, args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return res.returncode, res.stdout or "", res.stderr or ""
    except FileNotFoundError:
        return 127, "", "git not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "git command timed out"


def _git_toplevel(cwd: str) -> str | None:
    code, out, _ = _git_run(cwd, ["rev-parse", "--show-toplevel"], timeout=5)
    if code != 0 or not out.strip():
        return None
    return os.path.realpath(out.strip())


def _parse_porcelain(out: str) -> tuple[str, str, int, int, list[dict]]:
    branch, upstream, ahead, behind = "", "", 0, 0
    files: list[dict] = []
    for raw in out.splitlines():
        if raw.startswith("## "):
            hdr = raw[3:].strip()
            if hdr.startswith("No commits yet on "):
                branch = hdr[len("No commits yet on "):].strip()
            elif hdr.startswith("HEAD "):
                branch = "HEAD"
            else:
                m = re.match(r"^([^\s.]+)(?:\.\.\.([^\s\[]+))?(?:\s+\[(.+)\])?", hdr)
                if m:
                    branch = m.group(1) or ""
                    upstream = m.group(2) or ""
                    meta = m.group(3) or ""
                    ma = re.search(r"ahead (\d+)", meta)
                    mb = re.search(r"behind (\d+)", meta)
                    if ma:
                        ahead = int(ma.group(1))
                    if mb:
                        behind = int(mb.group(1))
            continue
        if len(raw) < 4:
            continue
        x, y = raw[0], raw[1]
        path = raw[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        if x == "?" and y == "?":
            st = "U"
        elif x == "A" or y == "A":
            st = "A"
        elif x == "D" or y == "D":
            st = "D"
        elif x == "R" or y == "R":
            st = "R"
        else:
            st = "M"
        files.append({
            "path": path.replace("\\", "/"),
            "status": st,
            "staged": x not in (" ", "?"),
            "unstaged": y != " ",
            "add": 0,
            "del": 0,
        })
    return branch, upstream, ahead, behind, files


def _numstat_map(cwd: str, cached: bool) -> dict[str, tuple[int, int]]:
    args = ["diff", "--numstat"] + (["--cached"] if cached else [])
    code, out, _ = _git_run(cwd, args, timeout=10)
    if code != 0:
        return {}
    res: dict[str, tuple[int, int]] = {}
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        a, d, p = parts
        add = int(a) if a.isdigit() else 0
        dl = int(d) if d.isdigit() else 0
        p = p.replace("\\", "/")
        prev = res.get(p, (0, 0))
        res[p] = (prev[0] + add, prev[1] + dl)
    return res


def _count_text_lines(path: str, limit: int = 2000) -> int:
    try:
        if os.path.getsize(path) > 512 * 1024:
            return 0
        with open(path, "rb") as f:
            head = f.read(4096)
            if b"\x00" in head:
                return 0
            data = head + f.read(512 * 1024)
        return min(limit, data.count(b"\n") + (0 if not data or data.endswith(b"\n") else 1))
    except OSError:
        return 0


def ws_git_status(cwd: str) -> dict:
    root = _ws_root(cwd)
    top = _git_toplevel(root)
    if not top:
        return {"ok": True, "is_git": False, "branch": "", "upstream": "", "ahead": 0, "behind": 0,
                "files": [], "total_add": 0, "total_del": 0}
    code, out, err = _git_run(top, ["status", "--porcelain=v1", "-b", "-uall"], timeout=10)
    if code != 0:
        raise ToolPathError(err.strip() or "git status failed")
    branch, upstream, ahead, behind, files = _parse_porcelain(out)
    ns_work = _numstat_map(top, False)
    ns_idx = _numstat_map(top, True)
    total_add = 0
    total_del = 0
    untracked_counted = 0
    for idx, f in enumerate(files):
        p = f["path"]
        w = ns_work.get(p, (0, 0))
        c = ns_idx.get(p, (0, 0))
        add = w[0] + c[0]
        dl = w[1] + c[1]
        if f["status"] == "U" and add == 0 and idx < 300 and untracked_counted < 40:
            untracked_counted += 1
            add = _count_text_lines(os.path.join(top, p))
        if idx < 300:
            f["add"] = add
            f["del"] = dl
        total_add += add
        total_del += dl
    return {
        "ok": True,
        "is_git": True,
        "branch": branch,
        "upstream": upstream,
        "ahead": ahead,
        "behind": behind,
        "files": files[:300],
        "total_files": len(files),
        "truncated": len(files) > 300,
        "total_add": total_add,
        "total_del": total_del,
    }


def _parse_unified_diff(raw: str, max_lines: int = WS_DIFF_MAX_LINES) -> tuple[list[dict], bool]:
    files: list[dict] = []
    cur: dict | None = None
    hunk: dict | None = None
    old_ln = 0
    new_ln = 0
    total_lines = 0
    truncated = False
    for line in raw.splitlines():
        if line.startswith("diff --git "):
            if cur:
                files.append(cur)
            m = re.match(r"^diff --git a/(.+) b/(.+)$", line)
            path = (m.group(2) if m else line[11:]).strip().strip('"')
            cur = {"path": path, "add": 0, "del": 0, "binary": False, "truncated": False, "hunks": []}
            hunk = None
            continue
        if cur is None:
            continue
        if line.startswith("Binary files ") or line == "GIT binary patch":
            cur["binary"] = True
            continue
        if line.startswith("--- ") or line.startswith("+++ ") or line.startswith("index ") or line.startswith("new file") or line.startswith("deleted file") or line.startswith("old mode") or line.startswith("new mode") or line.startswith("rename "):
            continue
        hm = _HUNK_RE.match(line)
        if hm:
            old_ln = int(hm.group(1))
            new_ln = int(hm.group(2))
            hunk = {"header": line, "lines": []}
            cur["hunks"].append(hunk)
            continue
        if hunk is None:
            continue
        if total_lines >= max_lines:
            cur["truncated"] = True
            truncated = True
            break
        if line.startswith("+"):
            hunk["lines"].append({"kind": "add", "old": None, "new": new_ln, "text": line[1:]})
            new_ln += 1
            cur["add"] += 1
            total_lines += 1
        elif line.startswith("-"):
            hunk["lines"].append({"kind": "del", "old": old_ln, "new": None, "text": line[1:]})
            old_ln += 1
            cur["del"] += 1
            total_lines += 1
        elif line.startswith(" "):
            hunk["lines"].append({"kind": "ctx", "old": old_ln, "new": new_ln, "text": line[1:]})
            old_ln += 1
            new_ln += 1
            total_lines += 1
    if cur:
        files.append(cur)
    return files, truncated


def ws_git_diff(cwd: str, rel_path: str | None = None) -> dict:
    root = _ws_root(cwd)
    top = _git_toplevel(root)
    if not top:
        return {"ok": True, "is_git": False, "files": [], "truncated": False}
    target_rel = None
    if rel_path:
        real, target_rel = _ws_resolve(top, rel_path)
    # Check if HEAD exists; on fresh repos without commits fall back to `git diff`
    has_head = _git_run(top, ["rev-parse", "--verify", "HEAD"], timeout=5)[0] == 0
    args = ["diff", "--no-color", "-U3"] + (["HEAD"] if has_head else [])
    if target_rel:
        args += ["--", target_rel]
    code, out, err = _git_run(top, args, timeout=15)
    if code != 0:
        raise ToolPathError(err.strip() or "git diff failed")
    truncated = False
    if len(out) > WS_DIFF_MAX_BYTES:
        out = out[:WS_DIFF_MAX_BYTES]
        truncated = True
    files, lines_cut = _parse_unified_diff(out)
    truncated = truncated or lines_cut
    # If a specific untracked file was requested and produced empty diff, synthesize pure "+" hunk
    if target_rel and not files:
        real = os.path.join(top, target_rel)
        if os.path.isfile(real):
            try:
                with open(real, "rb") as f:
                    sample = f.read(4096)
                if b"\x00" in sample:
                    files.append({"path": target_rel, "add": 0, "del": 0, "binary": True, "truncated": False, "hunks": []})
                else:
                    with open(real, "r", encoding="utf-8", errors="replace") as f:
                        all_lines = f.read(WS_DIFF_MAX_BYTES).splitlines()
                    cut = len(all_lines) > 400
                    shown = all_lines[:400]
                    files.append({
                        "path": target_rel,
                        "add": len(shown),
                        "del": 0,
                        "binary": False,
                        "truncated": cut,
                        "hunks": [{"header": f"@@ -0,0 +1,{len(shown)} @@",
                                   "lines": [{"kind": "add", "old": None, "new": i + 1, "text": l} for i, l in enumerate(shown)]}],
                    })
            except OSError:
                pass
    return {"ok": True, "is_git": True, "files": files, "truncated": truncated}


def ws_git_op(cwd: str, op: str, *, message: str = "", paths: list[str] | None = None,
              title: str = "", body: str = "") -> dict:
    root = _ws_root(cwd)
    top = _git_toplevel(root)
    if not top:
        raise ToolPathError("not a git repository")
    op = (op or "").strip().lower()
    if op == "stage":
        if paths:
            clean_paths = [_ws_resolve(top, p)[1] for p in paths[:200] if p]
            if not clean_paths:
                raise ToolPathError("no paths to stage")
            code, _, err = _git_run(top, ["add", "--", *clean_paths], timeout=20)
        else:
            code, _, err = _git_run(top, ["add", "-A"], timeout=20)
        if code != 0:
            raise ToolPathError(err.strip() or "git add failed")
        return {"ok": True, "op": "stage"}
    if op == "unstage":
        clean_paths = [_ws_resolve(top, p)[1] for p in (paths or [])[:200] if p]
        has_head = _git_run(top, ["rev-parse", "--verify", "HEAD"], timeout=5)[0] == 0
        if has_head:
            args = ["reset", "HEAD", "--", *clean_paths] if clean_paths else ["reset", "HEAD"]
        else:
            args = ["rm", "--cached", "-r", "--", *clean_paths] if clean_paths else ["rm", "--cached", "-r", "."]
        code, _, err = _git_run(top, args, timeout=20)
        if code != 0:
            raise ToolPathError(err.strip() or "git unstage failed")
        return {"ok": True, "op": "unstage"}
    if op == "discard":
        clean_paths = [_ws_resolve(top, p)[1] for p in (paths or [])[:100] if p]
        if not clean_paths:
            raise ToolPathError("paths are required for discard")
        has_head = _git_run(top, ["rev-parse", "--verify", "HEAD"], timeout=5)[0] == 0
        for rel in clean_paths:
            if rel == ".git" or rel.startswith(".git/"):
                raise ToolPathError("cannot discard .git")
            real = os.path.join(top, rel)
            tracked = _git_run(top, ["ls-files", "--error-unmatch", "--", rel], timeout=5)[0] == 0
            if tracked:
                if has_head:
                    _git_run(top, ["reset", "HEAD", "--", rel], timeout=10)
                    code, _, err = _git_run(top, ["checkout", "HEAD", "--", rel], timeout=15)
                else:
                    code, _, err = _git_run(top, ["rm", "-f", "--", rel], timeout=15)
                if code != 0:
                    raise ToolPathError(err.strip() or f"git discard failed for {rel}")
            else:
                if os.path.isdir(real) and not os.path.islink(real):
                    shutil.rmtree(real)
                elif os.path.lexists(real):
                    os.unlink(real)
        return {"ok": True, "op": "discard", "paths": clean_paths}
    if op == "commit":
        msg = (message or "").strip()[:500]
        if not msg:
            raise ToolPathError("commit message is required")
        if paths:
            clean_paths = [_ws_resolve(top, p)[1] for p in paths[:200] if p]
            if not clean_paths:
                raise ToolPathError("no files selected")
            code, _, err = _git_run(top, ["add", "--", *clean_paths], timeout=20)
            if code != 0:
                raise ToolPathError(err.strip() or "git add failed")
            code, out, err = _git_run(top, ["commit", "-m", msg, "--", *clean_paths], timeout=30)
        else:
            code, _, err = _git_run(top, ["add", "-A"], timeout=20)
            if code != 0:
                raise ToolPathError(err.strip() or "git add failed")
            code, out, err = _git_run(top, ["commit", "-m", msg], timeout=30)
        if code != 0:
            raise ToolPathError((err or out).strip() or "git commit failed")
        _, sha, _ = _git_run(top, ["rev-parse", "--short", "HEAD"], timeout=5)
        return {"ok": True, "op": "commit", "commit": sha.strip(), "output": (out or err).strip()[:2000]}
    if op == "push":
        code, out, err = _git_run(top, ["push"], timeout=60)
        if code != 0 and "no upstream branch" in (err + out).lower():
            code, out, err = _git_run(top, ["push", "-u", "origin", "HEAD"], timeout=60)
        if code != 0:
            raise ToolPathError((err or out).strip() or "git push failed")
        return {"ok": True, "op": "push", "output": (out or err).strip()[:2000]}
    if op == "pr":
        if not shutil.which("gh"):
            raise ToolPathError("GitHub CLI (gh) is not installed on this machine")
        cmd = ["gh", "pr", "create"]
        t = (title or "").strip()[:200]
        b = (body or "").strip()[:4000]
        if t:
            cmd += ["--title", t, "--body", b]
        else:
            cmd += ["--fill"]
        try:
            res = subprocess.run(cmd, cwd=top, stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=45)
        except subprocess.TimeoutExpired:
            raise ToolPathError("gh pr create timed out")
        text = (res.stdout or "") + "\n" + (res.stderr or "")
        if res.returncode != 0:
            raise ToolPathError(text.strip()[:1200] or "gh pr create failed")
        m = re.search(r"https?://\S+", text)
        return {"ok": True, "op": "pr", "url": m.group(0) if m else "", "output": text.strip()[:2000]}
    raise ToolPathError("unsupported git operation")


def ws_files(cwd: str, rel_dir: str = "", query: str = "") -> dict:
    root = _ws_root(cwd)
    target, norm_dir = _ws_resolve(root, rel_dir, allow_dir=True)
    if not os.path.isdir(target):
        raise ToolPathError("directory not found")
    # Fast git status overlay so modified/untracked files show M/A/U markers
    git_map: dict[str, str] = {}
    top = _git_toplevel(root)
    if top:
        code, out, _ = _git_run(top, ["status", "--porcelain=v1", "-uall"], timeout=5)
        if code == 0:
            _, _, _, _, gfiles = _parse_porcelain(out)
            for gf in gfiles:
                full = os.path.realpath(os.path.join(top, gf["path"]))
                if _under(full, root):
                    git_map[os.path.relpath(full, root).replace("\\", "/")] = gf["status"]
    q = (query or "").strip().lower()
    entries: list[dict] = []
    if q:
        seen = 0
        for dp, dnames, fnames in os.walk(root):
            dnames[:] = sorted(d for d in dnames if d not in SKIP_DIRS)
            for fn in sorted(fnames):
                seen += 1
                if seen > 15000 or len(entries) >= WS_SEARCH_MAX:
                    break
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if q in rel.lower():
                    try:
                        sz = os.path.getsize(full)
                    except OSError:
                        sz = 0
                    entries.append({
                        "name": fn,
                        "path": rel,
                        "dir": os.path.dirname(rel),
                        "is_dir": False,
                        "size": sz,
                        "git": git_map.get(rel, ""),
                    })
            if seen > 15000 or len(entries) >= WS_SEARCH_MAX:
                break
        return {"ok": True, "dir": norm_dir, "query": query.strip(), "entries": entries, "truncated": len(entries) >= WS_SEARCH_MAX}
    dirs: list[dict] = []
    files: list[dict] = []
    try:
        with os.scandir(target) as it:
            for de in it:
                if de.name in (".git", "__pycache__"):
                    continue
                try:
                    is_d = de.is_dir(follow_symlinks=False)
                    sz = 0 if is_d else de.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                rel = f"{norm_dir}/{de.name}" if norm_dir else de.name
                row = {"name": de.name, "path": rel, "is_dir": is_d, "size": sz, "git": git_map.get(rel, "")}
                (dirs if is_d else files).append(row)
    except OSError as e:
        raise ToolPathError(str(e))
    dirs.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    combined = dirs + files
    return {"ok": True, "dir": norm_dir, "query": "", "entries": combined[:WS_FILES_MAX], "truncated": len(combined) > WS_FILES_MAX}


def ws_file_read(cwd: str, rel_path: str, offset: int = 1, limit: int = 300) -> dict:
    real, norm = _ws_resolve(cwd, rel_path)
    if not os.path.isfile(real):
        raise ToolPathError("file not found")
    size = os.path.getsize(real)
    with open(real, "rb") as f:
        sample = f.read(4096)
    if b"\x00" in sample:
        return {"ok": True, "path": norm, "binary": True, "size": size, "lines": [], "total_lines": 0, "truncated": False}
    off = max(1, int(offset or 1))
    lim = max(1, min(WS_FILE_MAX_LINES, int(limit or 300)))
    lines: list[dict] = []
    total = 0
    truncated = False
    with open(real, "r", encoding="utf-8", errors="replace") as f:
        for idx, raw in enumerate(f, start=1):
            total = idx
            if idx < off:
                continue
            if len(lines) < lim:
                lines.append({"ln": idx, "text": raw.rstrip("\r\n")})
            else:
                truncated = True
    return {
        "ok": True,
        "path": norm,
        "binary": False,
        "size": size,
        "offset": off,
        "limit": lim,
        "total_lines": total,
        "truncated": truncated,
        "lines": lines,
    }


WS_WRITE_MAX_BYTES = 1_000_000


def ws_file_write(cwd: str, rel_path: str, content: str) -> dict:
    """Атомарная запись текстового файла внутри рабочей папки сессии (быстрый редактор в Files)."""
    real, norm = _ws_resolve(cwd, rel_path)
    if norm == ".git" or norm.startswith(".git/"):
        raise ToolPathError("cannot edit files inside .git")
    raw = str(content if content is not None else "").encode("utf-8")
    if len(raw) > WS_WRITE_MAX_BYTES:
        raise ToolPathError("file is too large (max 1 MB)")
    parent = os.path.dirname(real)
    if not os.path.isdir(parent):
        raise ToolPathError("parent directory does not exist")
    tmp = f"{real}.yune-tmp-{os.getpid()}-{os.urandom(3).hex()}"
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, real)
    except OSError as e:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise ToolPathError(str(e)) from None
    lines_n = raw.count(b"\n") + (0 if not raw or raw.endswith(b"\n") else 1)
    return {"ok": True, "path": norm, "size": len(raw), "lines": lines_n}


_SECRET_FILE_RE = re.compile(r"(^|/)\.env(\.|$)|\.(pem|key|p12|pfx|jks|kdbx)$", re.I)
WS_PATCH_MAX_BYTES = 200_000
WS_UNTRACKED_MAX_FILES = 10
WS_UNTRACKED_MAX_FILE = 32_000
WS_UNTRACKED_MAX_TOTAL = 128_000


def ws_git_export_patch(cwd: str) -> dict:
    """Экспорт незакоммиченных изменений (git diff HEAD + безопасные текстовые untracked-файлы) для cross-machine handoff."""
    root = _ws_root(cwd)
    top = _git_toplevel(root)
    if not top:
        return {"is_git": False, "branch": "", "remote_url": "", "head": "", "patch": "", "untracked": [], "skipped": []}
    _, branch, _ = _git_run(top, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=5)
    _, remote_url, _ = _git_run(top, ["remote", "get-url", "origin"], timeout=5)
    _, head, _ = _git_run(top, ["rev-parse", "--short", "HEAD"], timeout=5)
    has_head = bool(head.strip())
    args = ["diff", "--no-color"] + (["HEAD"] if has_head else [])
    code, diff_out, _ = _git_run(top, args, timeout=15)
    patch = diff_out if code == 0 else ""
    truncated = False
    if len(patch.encode("utf-8", errors="replace")) > WS_PATCH_MAX_BYTES:
        patch = patch[:WS_PATCH_MAX_BYTES]
        truncated = True
    untracked: list[dict] = []
    skipped: list[str] = []
    total_u = 0
    st_code, st_out, _ = _git_run(top, ["status", "--porcelain=v1", "-uall"], timeout=10)
    if st_code == 0:
        _, _, _, _, files = _parse_porcelain(st_out)
        for f in files:
            if f["status"] != "U":
                continue
            rel = f["path"]
            if _SECRET_FILE_RE.search(rel):
                skipped.append(rel)
                continue
            if len(untracked) >= WS_UNTRACKED_MAX_FILES:
                skipped.append(rel)
                continue
            real = os.path.join(top, rel)
            if not os.path.isfile(real) or os.path.islink(real):
                continue
            try:
                sz = os.path.getsize(real)
                if sz > WS_UNTRACKED_MAX_FILE or total_u + sz > WS_UNTRACKED_MAX_TOTAL:
                    skipped.append(rel)
                    continue
                raw = open(real, "rb").read()
                if b"\x00" in raw[:4096]:
                    skipped.append(rel)
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
            untracked.append({"path": rel, "content": text})
            total_u += len(raw)
    return {
        "is_git": True,
        "branch": branch.strip() if branch.strip() != "HEAD" else "",
        "remote_url": remote_url.strip(),
        "head": head.strip(),
        "patch": patch,
        "patch_truncated": truncated,
        "untracked": untracked,
        "skipped": skipped[:30],
    }


def ws_git_apply_patch(cwd: str, patch: str = "", untracked: list[dict] | None = None) -> dict:
    """Применить git-патч и untracked-файлы на целевой машине при cross-machine handoff."""
    root = _ws_root(cwd)
    top = _git_toplevel(root) or root
    applied_patch = False
    warnings: list[str] = []
    written: list[str] = []
    if patch and patch.strip():
        if not _git_toplevel(root):
            warnings.append("target folder is not a git repository")
        else:
            try:
                res = subprocess.run(
                    ["git", "-C", top, "apply", "--3way", "--whitespace=nowarn", "-"],
                    input=patch, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                )
                if res.returncode == 0:
                    applied_patch = True
                else:
                    res2 = subprocess.run(
                        ["git", "-C", top, "apply", "--whitespace=nowarn", "--reject", "-"],
                        input=patch, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                    )
                    if res2.returncode == 0:
                        applied_patch = True
                    else:
                        warnings.append(((res.stderr or res2.stderr or "").strip()[:300]) or "git apply had conflicts")
            except (OSError, subprocess.SubprocessError) as e:
                warnings.append(str(e)[:200])
    for item in (untracked or [])[:WS_UNTRACKED_MAX_FILES]:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("path") or "").strip()
        content = item.get("content")
        if not rel or not isinstance(content, str) or _SECRET_FILE_RE.search(rel):
            continue
        try:
            real, norm = _ws_resolve(top, rel)
            if norm == ".git" or norm.startswith(".git/"):
                continue
            os.makedirs(os.path.dirname(real), exist_ok=True)
            with open(real, "w", encoding="utf-8") as f:
                f.write(content[:WS_UNTRACKED_MAX_FILE])
            written.append(norm)
        except (ToolPathError, OSError) as e:
            warnings.append(f"{rel}: {e}")
    return {"applied": applied_patch or bool(written), "patch_applied": applied_patch,
            "untracked_written": written, "warnings": warnings}


async def ws_term_exec(cwd: str, cmd: str, timeout: int = 30) -> dict:
    root = _ws_root(cwd)
    cmd = (cmd or "").strip()
    if not cmd:
        raise ToolPathError("empty command")
    if len(cmd) > 4000:
        raise ToolPathError("command is too long")
    timeout = max(1, min(60, int(timeout or 30)))
    t0 = time.monotonic()
    kwargs: dict = {"cwd": root, "stdin": asyncio.subprocess.DEVNULL,
                    "stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.STDOUT}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(*_shell_argv(cmd), **kwargs)
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    chunks: list[str] = []
    size = 0
    timed_out = False

    async def reader() -> None:
        nonlocal size
        assert proc.stdout is not None
        while True:
            buf = await proc.stdout.read(8192)
            if not buf:
                break
            text = dec.decode(buf)
            chunks.append(text)
            size += len(text)
            while size > EXEC_MAX_BYTES * 4 and len(chunks) > 2:
                size -= len(chunks.pop(1))
        tail = dec.decode(b"", final=True)
        if tail:
            chunks.append(tail)

    try:
        await asyncio.wait_for(asyncio.gather(reader(), proc.wait()), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        _kill_proc(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            try:
                if os.name == "nt":
                    proc.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    raw = "".join(chunks)
    out, truncated = _clip(raw, EXEC_MAX_BYTES)
    code = proc.returncode if not timed_out else -1
    return {
        "ok": True,
        "cmd": cmd,
        "code": code,
        "timed_out": timed_out,
        "secs": round(time.monotonic() - t0, 2),
        "truncated": truncated,
        "output": out,
    }
