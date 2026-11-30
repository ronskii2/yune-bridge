"""A key the owner typed on the site — straight into an env file on this machine (Yune MCP tool request_secret).

The agent asks through Yune (the site calls POST /sessions/{id}/asksecret), the owner sees a closed field in the session
feed, the value goes site → bridge → file. It never reaches the agent, the feed, the bridge database or a log: the agent
gets only the variable name and the path.

Only env files (.env, .env.local, prod.env…), never a file git tracks: the value would leave with the next commit.
"""
from __future__ import annotations

import os
import re
import subprocess

NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,80}$")
FILE_RE = re.compile(r"^(?:\.env(?:\.[A-Za-z0-9_-]+)*|[A-Za-z0-9_.-]+\.env)$")
SAMPLE_RE = re.compile(r"(?:^|[._-])(?:example|sample|template|dist)(?:$|[._-])", re.IGNORECASE)
PLAIN_RE = re.compile(r"^[A-Za-z0-9_./:@%+=,-]*$")
MAX_VALUE = 8000


class SecretError(Exception):
    pass


def _git(path: str, *args: str) -> int | None:
    """Exit code of a git check on this file; None — not a repository or no git."""
    try:
        return subprocess.run(["git", "-C", os.path.dirname(path), *args, path], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve(cwd: str, raw: str) -> str:
    """Env file the agent named → absolute path; SecretError says what is wrong with it."""
    path = os.path.expanduser(raw.strip() or ".env")
    path = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    base = os.path.basename(path)
    if not FILE_RE.match(base) or SAMPLE_RE.search(base):
        raise SecretError("path must be an env file: .env, .env.<name> or <name>.env (not an example file)")
    if not os.path.isdir(os.path.dirname(path)):
        raise SecretError("no such folder: " + os.path.dirname(path))
    if os.path.exists(path) and not os.path.isfile(path):
        raise SecretError("not a file: " + path)
    if _git(path, "ls-files", "--error-unmatch", "--") == 0:
        raise SecretError(f"{path} is tracked by git — the key would be committed; use a git-ignored env file")
    return path


def unignored(path: str) -> bool:
    """The file is inside a git repository and is not ignored there (check-ignore: 0 ignored, 1 not, 128 no repo)."""
    return _git(path, "check-ignore", "-q", "--") == 1


def quote(value: str) -> str:
    if PLAIN_RE.match(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    if any(c in value for c in '"\\$`'):
        raise SecretError("the value mixes quotes of both kinds — put it into the file by hand")
    return f'"{value}"'


def save(path: str, name: str, value: str) -> bool:
    """NAME=value: replace the line with this name or append. True — the variable was there. A new file gets mode 600."""
    value = value.strip()
    if not value or len(value) > MAX_VALUE or any(ord(c) < 32 for c in value):
        raise SecretError("empty value, a line break inside, or too long")
    quoted = quote(value)
    if not os.path.exists(path):
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        with open(path, "r+", encoding="utf-8") as f:
            lines, found = f.read().splitlines(), False
            for i, line in enumerate(lines):
                m = re.match(r"^\s*(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
                if m and m.group(2) == name:
                    lines[i], found = f"{m.group(1) or ''}{name}={quoted}", True
            if not found:
                lines.append(f"{name}={quoted}")
            f.seek(0)
            f.write("\n".join(lines) + "\n")
            f.truncate()
    except UnicodeDecodeError:
        raise SecretError(f"{path} is not a text file") from None
    return found
