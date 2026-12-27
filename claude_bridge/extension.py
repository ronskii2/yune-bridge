from __future__ import annotations

import importlib
import logging
import os

log = logging.getLogger("claude_bridge")

_mod = None
_tried = False


def load(host_dir: str | None = None):
    global _mod, _tried
    if host_dir:
        import claude_bridge
        path = os.path.realpath(os.path.expanduser(host_dir))
        if path not in claude_bridge.__path__:
            claude_bridge.__path__.append(path)
        _tried = False
    if _tried:
        return _mod
    _tried = True
    try:
        _mod = importlib.import_module("claude_bridge.host")
    except ModuleNotFoundError as e:
        if e.name != "claude_bridge.host":
            log.exception("bridge extension failed to load")
        _mod = None
    except Exception:  # noqa: BLE001
        log.exception("bridge extension failed to load")
        _mod = None
    if _mod is not None:
        log.info("bridge extension: %s", getattr(_mod, "__file__", "?"))
    return _mod


def get():
    return load()


def attr(name: str, default=None):
    return getattr(get(), name, default)
