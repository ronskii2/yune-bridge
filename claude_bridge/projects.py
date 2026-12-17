"""Проекты машины для новой сессии: git-репозитории в папках поиска (+ «вся машина» — домашняя папка).

Папки поиска и отдельные папки — из настроек моста (~/.yune-bridge/config.json: roots, folders; папку, выбранную
на сайте «Другой папкой» — browse, add_folder, — мост дописывает в folders сам), окружения
CLAUDE_BRIDGE_ROOTS / CLAUDE_BRIDGE_FOLDERS (через os.pathsep) или местного расширения (extension.py: ROOTS, EXTRA,
NAMES); ничего нет — домашняя папка. Папка без git — тоже проект (ветки и правок у неё нет).

Карточка: имя, путь, ветка, последний коммит (тема, когда), сколько файлов изменено без коммита и сколько новых
файлов вне git (их бывает сотни — данные, снимки; показываются отдельно и блёкло). Порядок — по свежести
последнего коммита (у папки — по времени правки): над чем работали вчера, то и сверху.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

from . import extension

HOME = os.path.expanduser("~")
SKIP = {"proc", "sys", "dev", "run", "tmp", "var", "usr", "lib", "lib64", "bin", "sbin", "etc", "boot", "snap",
        "lost+found", "mnt", "media", "opt", "srv", "root", "home", ".cache", ".local", ".npm", ".t3", ".claude",
        ".codex", "worktrees", "postgres-data", "backups", "node_modules", "Library", "AppData", "Applications"}

_roots: tuple[str, ...] | None = None
_folders: tuple[str, ...] = ()
_save = None          # сохранить отдельные папки (ПК: в config.json моста); нет — выбранная папка живёт до перезапуска
BROWSE_MAX = 500      # подпапок в одном окне выбора

# Значок проекта (как у T3 Code): favicon, apple-touch-icon, logo, icon, avatar — по всему проекту до глубины ICON_DEPTH
# (без node_modules, .git, сборок): у веб-проектов он лежит в public/, static/, assets/… Ищем один раз и
# запоминаем путь (~/.yune-bridge/icons.json): найденный не ищем снова, пока файл на месте; не нашли — ещё раз через
# неделю. Сайт берёт картинку по /projects/icon — в списке проектов только её версия
ICON_KINDS = ("favicon", "apple-touch-icon", "logo", "logotype", "icon", "app-icon", "avatar", "logo-mark", "mark")
ICON_EXT = (".svg", ".png", ".ico", ".webp", ".jpg")
ICON_RE = re.compile(r"^(" + "|".join(re.escape(k) for k in ICON_KINDS) + r")([-_.@][\w.@-]*)?(" +
                     "|".join(re.escape(e) for e in ICON_EXT) + r")$", re.I)
ICON_SKIP = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "out", "target", "vendor",
             "coverage", "worktrees", ".next", ".nuxt", ".cache", "Pods", "DerivedData", "site-packages", "tmp", "logs"}
ICON_DEPTH = 4
ICON_SCAN_MAX = 20000     # записей папок за один поиск (по уровням, мелкие — первыми); большой репозиторий — не дольше
ICON_MAX = 512 * 1024
ICON_RETRY_SEC = 7 * 86400
ICON_CACHE_V = 2          # поменялся способ поиска — прежние «не нашли» ищем заново
ICON_MIME = {".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".webp": "image/webp",
             ".jpg": "image/jpeg"}
_icons: dict | None = None


def configure(roots: list[str] | None = None, folders: list[str] | None = None, save=None) -> None:
    """Папки поиска и отдельные папки (ПК: из config.json моста). Без вызова — окружение, расширение или ~."""
    global _roots, _folders, _save
    _roots = tuple(os.path.expanduser(r) for r in roots) if roots else None
    _folders = tuple(os.path.expanduser(f) for f in folders or [])
    _save = save


def _search_roots() -> tuple[str, ...]:
    if _roots:
        return _roots
    env = os.environ.get("CLAUDE_BRIDGE_ROOTS")
    if env:
        return tuple(os.path.expanduser(r) for r in env.split(os.pathsep) if r)
    return _host_roots() or (HOME,)


def names() -> dict[str, str]:
    """Имена проектов по пути (из расширения); нет имени — имя папки."""
    return extension.attr("NAMES") or {}


def _host_roots() -> tuple[str, ...]:
    return tuple(extension.attr("ROOTS") or ())


def _host_mode() -> bool:
    """Папки поиска — из расширения (своя раскладка машины, а не настройки)."""
    return bool(_host_roots()) and _search_roots() == _host_roots()


def _extra_folders() -> tuple[str, ...]:
    env = os.environ.get("CLAUDE_BRIDGE_FOLDERS")
    return _folders + (tuple(os.path.expanduser(f) for f in env.split(os.pathsep) if f) if env else ())


def home_card() -> dict:
    """«Без проекта» — вся машина: домашняя папка."""
    return {"id": "server", "name": (extension.attr("HOME_NAME") if _host_mode() else None) or "Home folder",
            "path": HOME,
            "branch": None, "subject": "No project — the whole machine", "when": None, "dirty": 0}


def _git(path: str, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _is_git(path: str) -> bool:
    return os.path.exists(os.path.join(path, ".git"))


def _icons_file() -> str:
    return os.path.join(os.environ.get("CLAUDE_BRIDGE_DATA") or os.path.join(HOME, ".yune-bridge"), "icons.json")


def _icons_db() -> dict:
    global _icons
    if _icons is None:
        try:
            with open(_icons_file(), encoding="utf-8") as f:
                _icons = json.load(f)
            if not isinstance(_icons, dict):
                _icons = {}
        except (OSError, ValueError):
            _icons = {}
    return _icons


def _icons_save() -> None:
    try:
        os.makedirs(os.path.dirname(_icons_file()), exist_ok=True)
        tmp = _icons_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_icons_db(), f, ensure_ascii=False)
        os.replace(tmp, _icons_file())
    except OSError:
        pass


def _icon_find(path: str) -> str:
    """Лучший значок проекта — путь от корня или "". Порядок: вид (favicon, apple-touch-icon, logo…), имя без
    приставки (logo.svg раньше logo-openai.png — чужие логотипы в статьях), мельче глубина, svg/png раньше ico."""
    best, best_key, seen = "", None, 0
    queue = collections.deque([(path, 0)])          # по уровням: у верхних папок значок вероятнее
    while queue:
        d, depth = queue.popleft()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > ICON_SCAN_MAX:
                return best
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < ICON_DEPTH and e.name not in ICON_SKIP and (not e.name.startswith(".") or e.name == ".github"):
                        queue.append((e.path, depth + 1))
                    continue
                m = ICON_RE.match(e.name)
                if not m or not e.is_file() or not 0 < e.stat().st_size <= ICON_MAX:
                    continue
            except OSError:
                continue
            rel = os.path.relpath(e.path, path)
            key = (ICON_KINDS.index(m.group(1).lower()), bool(m.group(2)), depth, ICON_EXT.index(m.group(3).lower()), len(rel), rel)
            if best_key is None or key < best_key:
                best, best_key = rel, key
    return best


def icon_file(path: str) -> str:
    """Значок проекта — полный путь к файлу или "" (из памяти; ищем, только если не искали или не нашли неделю назад)."""
    db = _icons_db()
    got = db.get(path)
    if isinstance(got, dict) and got.get("v") == ICON_CACHE_V:
        rel = got.get("file") or ""
        if rel and os.path.isfile(os.path.join(path, rel)):
            return os.path.join(path, rel)
        if not rel and time.time() - float(got.get("at") or 0) < ICON_RETRY_SEC:
            return ""
    rel = _icon_find(path)
    db[path] = {"file": rel, "at": int(time.time()), "v": ICON_CACHE_V}
    _icons_save()
    return os.path.join(path, rel) if rel else ""


# ── виды проекта и свой значок ───────────────────────────────────────────────────────────────────────────────
# Вид — та же папка под другим именем (расширение: VIEWS = {путь: [{"key", "name", "icon", "note"}]}): один код,
# несколько витрин. Каждый вид — своя строка в списке (id «путь#key»), свои сессии и значок; note — первой строкой
# агенту в начале сессии (над чем работаем). Свой значок (выбрал человек на сайте) — сильнее найденного: картинка
# (~/.yune-bridge/project-icons/) или значок из набора сайта («i:<имя>» — сайт рисует его сам, по теме)
SET_RE = re.compile(r"^[a-z0-9-]{1,40}$")


def _views() -> dict:
    return extension.attr("VIEWS") or {}


def _split(project: str) -> tuple[str, str]:
    base, _, key = project.partition("#")
    return base, key


def _view(path: str, key: str) -> dict | None:
    return next((v for v in _views().get(path) or () if v.get("key") == key), None) if key else None


def _known(project: str) -> bool:
    base, key = _split(project)
    return base in candidates() and (not key or _view(base, key) is not None)


def _icon_source(project: str) -> tuple[str, str]:
    """Значок проекта (или вида) → ("set", имя) | ("file", полный путь) | ("", "")."""
    base, key = _split(project)
    own = _icons_db().get("@" + project)
    if isinstance(own, dict):
        if own.get("set"):
            return "set", own["set"]
        if own.get("file") and os.path.isfile(own["file"]):
            return "file", own["file"]
    view = _view(base, key)
    if view and view.get("icon") and os.path.isfile(os.path.join(base, view["icon"])):
        return "file", os.path.join(base, view["icon"])
    full = icon_file(base)
    return ("file", full) if full else ("", "")


def _own(project: str) -> dict:
    got = _icons_db().get("@" + project)
    return got if isinstance(got, dict) else {}


def _stamp(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{int(st.st_mtime)}-{st.st_size}"


def _icon_version(project: str) -> str | None:
    """Версия значка для сайта: «i:<имя>» — из набора; «<время>-<размер>» — картинка; к ней «|d<…>» — есть своя для
    тёмной темы, «|m» — одноцветный SVG (сайт красит его цветом текста — под тему сам)."""
    kind, value = _icon_source(project)
    if kind == "set":
        return "i:" + value
    if kind != "file":
        return None
    ver = _stamp(value)
    if not ver:
        return None
    own = _own(project)
    dark = own.get("dark")
    if dark and os.path.isfile(dark):
        ver += "|d" + (_stamp(dark) or "")
    if own.get("mono") and value.lower().endswith(".svg"):
        ver += "|m"
    return ver


def icon(project: str, theme: str | None = None) -> tuple[str, str] | None:
    """Картинка-значок проекта из списка (чужой путь не отдаём) → (файл, mime) или None; theme=dark — своя картинка
    для тёмной темы, если её загрузили (иначе общая)."""
    if not _known(project):
        return None
    kind, full = _icon_source(project)
    if kind == "file" and theme == "dark":
        dark = _own(project).get("dark")
        if dark and os.path.isfile(dark):
            full = dark
    mime = ICON_MIME.get(os.path.splitext(full)[1].lower()) if kind == "file" else None
    return (full, mime) if mime else None


def _sniff(data: bytes) -> str | None:
    head = data[:2048].lstrip().lower()
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"\x00\x00\x01\x00":
        return ".ico"
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return ".svg"
    return None


def set_icon(project: str, data: bytes | None = None, set_name: str | None = None, reset: bool = False,
             theme: str | None = None, mono: bool = False) -> str | None:
    """Свой значок проекта: картинка (data), значок набора сайта (set_name) или reset — снова найденный. → версия.
    theme=dark — картинка только для тёмной темы (reset с ним — убрать её); mono — SVG одноцветный: сайт красит его
    цветом текста, и он сам меняется с темой."""
    if not _known(project):
        raise ValueError("not_found")
    db, key = _icons_db(), "@" + project
    old = db.get(key) if isinstance(db.get(key), dict) else {}
    store = os.path.join(os.path.dirname(_icons_file()), "project-icons")
    if theme == "dark":
        cur = dict(old)
        was_dark = cur.pop("dark", None)
        if reset and was_dark and cur.get("file") == was_dark:   # она же была и светлой — убираем целиком
            cur.pop("file", None)
        if data:
            ext = _sniff(data)
            if not ext or len(data) > ICON_MAX:
                raise ValueError("bad_icon")
            os.makedirs(store, exist_ok=True)
            name = hashlib.sha1(project.encode()).hexdigest()[:16] + f"-dark-{int(time.time())}{ext}"
            with open(os.path.join(store, name), "wb") as f:
                f.write(data)
            cur["dark"] = os.path.join(store, name)
            if not cur.get("file"):                             # своей светлой нет — светлой остаётся найденная,
                src = _icon_source(project)                     # а нет и её — та же картинка в обеих темах
                cur["file"] = src[1] if src[0] == "file" else cur["dark"]
        elif not reset:
            raise ValueError("bad_icon")
        cur.pop("set", None)
        db[key] = cur
        if was_dark and was_dark != cur.get("dark") and os.path.dirname(was_dark) == store:
            try:
                os.remove(was_dark)
            except OSError:
                pass
        _icons_save()
        return _icon_version(project)
    if reset:
        db.pop(key, None)
        dark = old.get("dark")
        if dark and os.path.dirname(dark) == store:            # вместе со своей — и картинка тёмной темы
            try:
                os.remove(dark)
            except OSError:
                pass
    elif set_name:
        if not SET_RE.match(set_name):
            raise ValueError("bad_icon")
        db[key] = {"set": set_name}
    elif data:
        ext = _sniff(data)
        if not ext or len(data) > ICON_MAX:
            raise ValueError("bad_icon")
        os.makedirs(store, exist_ok=True)
        name = hashlib.sha1(project.encode()).hexdigest()[:16] + f"-{int(time.time())}{ext}"
        with open(os.path.join(store, name), "wb") as f:
            f.write(data)
        db[key] = {"file": os.path.join(store, name)}
        if old.get("dark"):                                     # своя для тёмной темы остаётся
            db[key]["dark"] = old["dark"]
        if mono and ext == ".svg":
            db[key]["mono"] = True
    else:
        raise ValueError("bad_icon")
    was = old.get("file")
    if was and was != (db.get(key) or {}).get("file") and os.path.dirname(was) == store:
        try:
            os.remove(was)
        except OSError:
            pass
    _icons_save()
    return _icon_version(project)


def _card(path: str) -> dict:
    card = _card_info(path)
    card["icon"] = _icon_version(path)
    return card


def _cards(path: str) -> list[dict]:
    """Карточки папки: одна — или по одной на каждый вид (VIEWS)."""
    views = _views().get(path)
    if not views:
        return [_card(path)]
    info, out = _card_info(path), []
    for v in views:
        pid = path + "#" + v["key"]
        out.append({**info, "id": pid, "name": v.get("name") or info["name"], "view": v["key"], "icon": _icon_version(pid)})
    return out


def _card_info(path: str) -> dict:
    name = names().get(path) or os.path.basename(path.rstrip("/\\")) or path
    if not _is_git(path):                       # папка без git: ни ветки, ни правок — время последней правки
        try:
            when = int(os.path.getmtime(path))
        except OSError:
            when = None
        return {"id": path, "name": name, "path": path, "branch": None, "subject": "", "when": when, "dirty": 0,
                "untracked": 0, "folder": True}
    log = _git(path, "log", "-1", "--format=%ct%x00%s")
    when, _, subject = log.partition("\x00")
    status = _git(path, "status", "--porcelain")
    lines = [line for line in status.splitlines() if line.strip()]
    return {"id": path, "name": name, "path": path, "branch": _git(path, "rev-parse", "--abbrev-ref", "HEAD") or None,
            "subject": subject[:140], "when": int(when) if when.isdigit() else None,
            "dirty": sum(1 for line in lines if not line.startswith("??")),       # изменены, но не закоммичены
            "untracked": sum(1 for line in lines if line.startswith("??"))}       # новые файлы, git о них не знает


def candidates() -> list[str]:
    found = []
    for root in _search_roots():
        try:
            entries = sorted(os.listdir(root))
        except OSError:
            continue
        for name in entries:
            path = os.path.join(root, name)
            if name in SKIP or name.startswith(".") or not os.path.isdir(path):
                continue
            real = os.path.realpath(path)
            if _is_git(real) and real not in found:
                found.append(real)
    if _host_mode():
        for path in extension.attr("EXTRA") or ():
            if _is_git(path) and path not in found:
                found.append(path)
    for folder in _extra_folders():
        real = os.path.realpath(folder)
        if os.path.isdir(real) and real not in found:
            found.append(real)
    return found


def listing() -> list[dict]:
    cards = [c for p in candidates() for c in _cards(p)]
    cards.sort(key=lambda c: c["when"] or 0, reverse=True)
    return cards + [home_card()]


ICLOUD = os.path.join(HOME, "Library", "Mobile Documents", "com~apple~CloudDocs")
FIND_MAX = 12          # папок в ответе поиска по имени
FIND_SEC = 4.0         # обход без Spotlight — не дольше
FIND_DEPTH = 5


def clean_path(text: str) -> str:
    """Путь, как его вставляют: в кавычках, «file://…», с «\\ » из Терминала, «iCloud Drive/…» из Finder."""
    from urllib.parse import unquote
    p = (text or "").strip().strip("'\"`").strip()
    if p.startswith("file://"):
        p = unquote(p[7:])
        if p.startswith("localhost/"):
            p = p[9:]
    if "\\" in p and os.sep == "/":
        p = re.sub(r"\\(.)", r"\1", p)            # «My\\ Folder» — экранирование оболочки
    for alias in ("~/iCloud Drive", "iCloud Drive", "~/iCloud"):
        if (p == alias or p.startswith(alias + "/")) and os.path.isdir(ICLOUD):
            p = ICLOUD + p[len(alias):]
            break
    if len(p) > 1:
        p = p.rstrip("/")
    return p


def _dir_item(path: str, wanted: list[str]) -> dict:
    item = {"name": os.path.basename(path), "path": path, "git": _is_git(path)}
    try:
        names = set(os.listdir(path))
    except PermissionError:
        item["access"] = False                         # macOS: Python моста не дали доступа к этой папке
        return item
    except OSError:
        names = set()
    item["hit"] = sum(1 for w in wanted if w in names)
    return item


def _spotlight(name: str) -> list[str]:
    """macOS: Spotlight знает папки и в iCloud Drive, и в «Общих» — без обхода диска."""
    if not shutil.which("mdfind"):
        return []
    q = name.replace("\\", "\\\\").replace('"', '\\"')
    try:
        out = subprocess.run(["mdfind", "-onlyin", HOME, f'kMDItemFSName == "{q}"c && kMDItemContentType == "public.folder"'],
                             capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line for line in out.splitlines() if line and os.path.basename(line).lower() == name.lower()]


def _walk_roots() -> list[str]:
    """Корни для поиска папки по имени: домашняя, папки поиска проектов (roots), iCloud Drive и CloudStorage."""
    raw = [HOME, *_search_roots()]
    if os.path.isdir(ICLOUD):
        raw.append(ICLOUD)
    cloud = os.path.join(HOME, "Library", "CloudStorage")      # Google Drive, Dropbox, OneDrive на Маке
    if os.path.isdir(cloud):
        raw.append(cloud)
    roots, seen = [], set()
    for r in raw:
        real = os.path.realpath(r)
        if real not in seen and os.path.isdir(real):
            seen.add(real)
            roots.append(real)
    return roots


def _walk(name: str, exact: bool = False) -> list[str]:
    """Без Spotlight: обход домашней папки, корней поиска (roots) и облаков вглубь до FIND_DEPTH, не дольше FIND_SEC."""
    exact_hits, part_hits, low, stop = [], [], name.lower(), time.monotonic() + FIND_SEC
    allow_partial = not exact and len(low) >= 2
    roots = _walk_roots()
    visited = set(roots)
    queue = collections.deque((r, 0) for r in roots)
    while queue and time.monotonic() < stop and len(exact_hits) < FIND_MAX:
        base, depth = queue.popleft()
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for e in entries:
            try:
                if e.name.startswith(".") or e.name in SKIP or not e.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            ename = e.name.lower()
            if ename == low:
                exact_hits.append(e.path)
            elif allow_partial and low in ename and len(part_hits) < FIND_MAX:
                part_hits.append(e.path)
            if depth + 1 < FIND_DEPTH and e.path not in visited:
                visited.add(e.path)
                queue.append((e.path, depth + 1))
    return exact_hits + part_hits[:max(0, FIND_MAX - len(exact_hits))]


def find(name: str, inside: list[str] | None = None) -> list[dict]:
    """Папка по имени — поиск в «Открыть папку» или когда папку перетащили на сайт (inside — имена внутри).
    Совпавшие по содержимому и точному имени — первыми; без доступа (access: False) — с пометкой, сайт подскажет,
    что включить."""
    name = (name or "").strip()
    if not name or "/" in name or len(name) > 255:
        return []
    low = name.lower()
    paths = _spotlight(name) or _walk(name, exact=bool(inside))
    seen, items = set(), []
    for p in paths:
        real = os.path.realpath(p)
        if real in seen or not os.path.isdir(real):
            continue
        seen.add(real)
        items.append(_dir_item(real, inside or []))
    items.sort(key=lambda x: (-(x.get("hit") or 0), x["name"].lower() != low, x["path"].count(os.sep), x["path"]))
    return items[:FIND_MAX]


def browse(path: str | None = None) -> dict:
    """Окно «Другая папка»: подпапки path (по умолчанию — домашняя), без скрытых; git — у репозитория.
    Нет такой папки — ValueError("not_found"), нет доступа (macOS: «Рабочий стол», «Документы» без разрешения) —
    ValueError("no_access")."""
    path = os.path.realpath(os.path.expanduser(clean_path(path or "") or HOME))
    if not os.path.isdir(path):
        raise ValueError("not_found")
    try:
        entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
    except PermissionError:
        raise ValueError("no_access") from None
    except OSError:
        raise ValueError("not_found") from None
    dirs = []
    for e in entries:
        try:
            if e.name.startswith(".") or not e.is_dir():
                continue
        except OSError:
            continue
        dirs.append({"name": e.name, "path": e.path, "git": _is_git(e.path)})
        if len(dirs) >= BROWSE_MAX:
            break
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else None, "home": HOME, "dirs": dirs}


def add_folder(path: str) -> dict:
    """Выбранная папка — в проекты (отдельные папки, folders): карточка проекта. Домашняя — «вся машина»."""
    global _folders
    path = clean_path(path or "")
    real = os.path.realpath(os.path.expanduser(path))
    if not path or not os.path.isdir(real):
        raise ValueError("not_found")
    if real == os.path.realpath(HOME):
        return home_card()
    if real not in candidates():
        _folders = _folders + (real,)
        if _save:
            _save(list(_folders))
    return _card(real)


# ── ветки (сайт, черновик сессии: «ветка» над полем) ─────────────────────────────────────────────────────────────
# Текущая ветка проекта — сессия в самой папке, как всегда. Другая или новая ветка — отдельный git worktree: ветку в
# папке проекта не переключаем, там могут идти другие сессии. Worktree — в данных моста (worktrees/<папка>-<хеш>/<ветка>)
WORKTREES = os.path.join(os.environ.get("CLAUDE_BRIDGE_DATA") or os.path.join(HOME, ".yune-bridge"), "worktrees")
_PROTECTED_BRANCHES = frozenset({"main", "master", "develop", "dev", "staging", "production", "prod"})
_AUTO_WT_RE = re.compile(r"^(?:task-\d{4}-\d{4}|handoff-)")
# вне git, но собирается заново: с такими файлами worktree открытой сессии убирать можно (.env и прочее — нельзя)
_REGENERABLE = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules", ".DS_Store"})
_GIT_OP_MARKERS = ("MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
                   "rebase-merge", "rebase-apply")


def _worktrees(path: str) -> dict[str, str]:
    """ветка → папка worktree, где она открыта (и сама папка проекта)."""
    trees, cur = {}, None
    for line in _git(path, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            cur = line[9:]
        elif line.startswith("branch refs/heads/") and cur:
            trees[line[18:]] = cur
    return trees


def branches(project: str) -> dict | None:
    """Локальные ветки проекта, свежие первыми; current — ветка папки проекта. Чужой путь — None, не git — пусто."""
    card = resolve(project)
    if not card:
        return None
    path = card["path"]
    if project == "server" or not _is_git(path):
        return {"current": None, "branches": []}
    current = _git(path, "rev-parse", "--abbrev-ref", "HEAD") or None
    trees = _worktrees(path)
    items = []
    for line in _git(path, "for-each-ref", "--sort=-committerdate", "--count=200",
                     "--format=%(refname:short)%00%(committerdate:unix)", "refs/heads").splitlines():
        name, _, when = line.partition("\x00")
        if name:
            tree = trees.get(name)
            items.append({"name": name, "when": int(when) if when.isdigit() else None, "current": name == current,
                          "worktree": tree if tree and tree != path else None})
    return {"current": current, "branches": items}


def branch_dir(project: str, branch: str, new: bool = False, start: str | None = None) -> str:
    """Папка для сессии на ветке: текущая ветка — папка проекта; ветка уже открыта в другом worktree — он; иначе новый
    worktree (new — с новой веткой от текущей; start — папка, от чьего HEAD её вести: поручение из сессии в worktree —
    от её ветки, а не от папки проекта). Ошибка — ValueError с английским текстом (сайт переводит)."""
    card = resolve(project)
    if not card or project == "server" or not _is_git(card["path"]):
        raise ValueError("not a git project")
    base, name = card["path"], (branch or "").strip()
    try:
        bad = not name or name.startswith("-") or subprocess.run(
            ["git", "check-ref-format", "--branch", name], capture_output=True, timeout=5).returncode != 0
    except (OSError, subprocess.SubprocessError):
        bad = True
    if bad:
        raise ValueError("bad branch name")
    exists = bool(_git(base, "rev-parse", "--verify", "--quiet", "refs/heads/" + name))
    if new and exists:
        raise ValueError("branch already exists")
    if not new and not exists:
        raise ValueError("no such branch")
    if not new and name == _git(base, "rev-parse", "--abbrev-ref", "HEAD"):
        return base
    trees = _worktrees(base)
    if not new and name in trees:
        return trees[name]
    folder = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(base.rstrip("/\\")) or "repo").strip("-.") or "repo"
    root = os.path.join(WORKTREES, folder + "-" + hashlib.sha1(base.encode()).hexdigest()[:6])
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "branch"
    target, n = os.path.join(root, slug), 2
    while os.path.exists(target):
        target, n = os.path.join(root, f"{slug}-{n}"), n + 1
    os.makedirs(root, exist_ok=True)
    head = _git(start, "rev-parse", "HEAD") if new and start else ""
    args = (["worktree", "add", "-b", name, target] + ([head] if head else [])) if new else ["worktree", "add", target, name]
    try:
        r = subprocess.run(["git", "-C", base, *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError("git worktree failed: " + str(e)[:200]) from None
    if r.returncode:
        raise ValueError("git worktree failed: " + ((r.stderr or r.stdout).strip()[:300] or str(r.returncode)))
    return target


def current_branch(path: str) -> str | None:
    """Текущая ветка git в папке (или worktree); не git или detached HEAD — None."""
    if not path or not os.path.isdir(path):
        return None
    name = _git(path, "rev-parse", "--abbrev-ref", "HEAD")
    return name if name and name != "HEAD" else None


def rename_branch(cwd: str, new_name: str, if_branch: str | None = None) -> str:
    """Переименовать локальную ветку в cwd (для авто-нейминга новой ветки).
    Если ветка уже сменилась (if_branch) или успела получить upstream — не трогаем и возвращаем текущую."""
    cur = current_branch(cwd)
    if not cur:
        raise ValueError("not on a git branch")
    if if_branch and cur != if_branch:
        return cur
    if _git(cwd, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"):
        return cur
    name = (new_name or "").strip()
    try:
        bad = not name or name.startswith("-") or subprocess.run(
            ["git", "check-ref-format", "--branch", name], capture_output=True, timeout=5).returncode != 0
    except (OSError, subprocess.SubprocessError):
        bad = True
    if bad:
        raise ValueError("bad branch name")
    if name == cur:
        return cur
    target, n = name, 2
    while _git(cwd, "rev-parse", "--verify", "--quiet", "refs/heads/" + target) and n <= 20:
        target, n = f"{name}-{n}", n + 1
    if _git(cwd, "rev-parse", "--verify", "--quiet", "refs/heads/" + target):
        raise ValueError("branch already exists")
    try:
        r = subprocess.run(["git", "-C", cwd, "branch", "-m", cur, target], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError("git branch rename failed: " + str(e)[:200]) from None
    if r.returncode:
        raise ValueError("git branch rename failed: " + ((r.stderr or r.stdout).strip()[:300] or str(r.returncode)))
    return target


def is_managed_worktree(path: str | None) -> bool:
    """True, только если path — существующая папка worktree строго внутри WORKTREES/<репо>-<хеш>/<ветка>."""
    if not path or not os.path.isdir(path):
        return False
    root = os.path.realpath(WORKTREES)
    real = os.path.realpath(path)
    try:
        if os.path.commonpath([root, real]) != root or real == root:
            return False
    except ValueError:
        return False
    rel = os.path.relpath(real, root)
    parts = [p for p in rel.split(os.sep) if p and p != "."]
    return len(parts) >= 2


def is_auto_worktree_dir(path: str | None) -> bool:
    """Авто-ветка (включая старые сессии до столбца branch_owned): папка worktree названа task-MMDD-HHMM* или handoff-*."""
    return bool(path and _AUTO_WT_RE.match(os.path.basename(os.path.normpath(path))))


def _worktree_base(cwd: str) -> tuple[str | None, str | None]:
    """(корень основного репозитория, git_dir worktree) для linked worktree; иначе (None, None)."""
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--git-dir", "--git-common-dir"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None, None
    if r.returncode != 0:
        return None, None
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None, None
    git_dir = os.path.realpath(lines[0] if os.path.isabs(lines[0]) else os.path.join(cwd, lines[0]))
    common_dir = os.path.realpath(lines[1] if os.path.isabs(lines[1]) else os.path.join(cwd, lines[1]))
    if git_dir == common_dir:
        return None, None                                       # это основной репозиторий, а не linked worktree
    base = os.path.dirname(common_dir) if os.path.basename(common_dir) == ".git" else common_dir
    if not os.path.isdir(base) or os.path.realpath(base) == os.path.realpath(cwd):
        return None, None
    return base, git_dir


def _is_merged(base: str, rev: str) -> bool:
    """True, если rev — предок HEAD основного репо, main, master или origin/HEAD (0 неслитых коммитов)."""
    targets = ["HEAD", "refs/heads/main", "refs/heads/master", "refs/remotes/origin/HEAD"]
    for ref in targets:
        try:
            if not _git(base, "rev-parse", "--verify", "--quiet", ref):
                continue
            r = subprocess.run(["git", "-C", base, "merge-base", "--is-ancestor", rev, ref],
                               capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _drop_branch(base: str, name: str | None, active_branches: set[str] | None = None) -> bool:
    """Удалить ненужную ветку (`git branch -d`, без -D): не защищённую, не занятую сессией или worktree."""
    if (not name or name in _PROTECTED_BRANCHES or name.startswith("release/")
            or (active_branches and name in active_branches) or name in _worktrees(base)):
        return False
    try:
        return subprocess.run(["git", "-C", base, "branch", "-d", name],
                              capture_output=True, text=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def drop_session_branch(project: str, branch: str | None, active_branches: set[str] | None = None) -> bool:
    """Ветка удалённой сессии, чью папку уборка убрала раньше (restore_worktree)."""
    card = resolve(project)
    return bool(card and project != "server" and _is_git(card["path"])
                and _drop_branch(card["path"], branch, active_branches))


def _has_private_files(cwd: str) -> bool:
    """Есть ли в папке файлы вне git, которые заново не собрать (.env, данные); не узнали — считаем, что есть."""
    try:
        r = subprocess.run(["git", "-C", cwd, "status", "--porcelain", "-z", "--ignored"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True
    if r.returncode != 0:
        return True
    for item in r.stdout.split("\0"):
        if item.startswith("!! "):
            parts = item[3:].rstrip("/").split("/")
            if not _REGENERABLE.intersection(parts) and not parts[-1].endswith((".log", ".pyc")):
                return True
    return False


def _removable(path: str) -> bool:
    """Все папки внутри можно очистить. Чужие (кэш, созданный контейнером от root) обрывали бы удаление на полпути."""
    if os.name == "nt":
        return True
    return all(os.access(d, os.W_OK | os.X_OK) for d, _, _ in os.walk(path))


def is_missing_worktree(cwd: str | None) -> bool:
    """Папка сессии — worktree моста, которого сейчас нет на диске."""
    if not cwd or os.path.exists(cwd):
        return False
    root, real = os.path.realpath(WORKTREES), os.path.realpath(cwd)
    return real.startswith(root + os.sep) and len(os.path.relpath(real, root).split(os.sep)) == 2


def restore_worktree(project: str, cwd: str, branch: str | None) -> None:
    """Вернуть убранный worktree на прежнее место: по этому пути агент находит свою историю. Ветки уже нет (вмержена и
    удалена) — она же заново от текущей. Ошибка — ValueError с английским текстом."""
    if not is_missing_worktree(cwd):
        return
    card = resolve(project)
    if not card or project == "server" or not _is_git(card["path"]) or not branch or branch.startswith("-"):
        raise ValueError("session folder is gone and cannot be restored")
    base = card["path"]
    _git(base, "worktree", "prune")
    exists = _git(base, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)
    os.makedirs(os.path.dirname(cwd), exist_ok=True)
    args = [cwd, branch] if exists else ["-b", branch, cwd]
    try:
        r = subprocess.run(["git", "-C", base, "worktree", "add", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError("git worktree failed: " + str(e)[:200]) from None
    if r.returncode:
        raise ValueError("git worktree failed: " + ((r.stderr or r.stdout).strip()[:300] or str(r.returncode)))


def cleanup_worktree(cwd: str, *, delete_branch: bool = False, active_branches: set[str] | None = None,
                     restorable: bool = False) -> dict:
    """Безопасно убрать неиспользуемый worktree (и его ветку, если delete_branch=True).
    Никогда не трогает основной репозиторий, грязный worktree (modified/untracked), незавершённый merge/rebase
    или ветку с неслитыми коммитами. Использует только `git worktree remove` (без --force) и `git branch -d` (без -D).
    restorable — сессия ещё открыта и папку вернёт restore_worktree: нужна ветка и никаких своих файлов вне git."""
    res = {"cwd": cwd, "removed_worktree": False, "removed_branch": None, "reason": "skipped"}
    if not is_managed_worktree(cwd):
        res["reason"] = "not_managed"
        return res
    base, git_dir = _worktree_base(cwd)
    if not base or not git_dir:
        res["reason"] = "not_linked"
        return res
    if any(os.path.exists(os.path.join(git_dir, m)) for m in _GIT_OP_MARKERS):
        res["reason"] = "in_progress"
        return res
    try:
        st = subprocess.run(["git", "-C", cwd, "status", "--porcelain"],
                            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        res["reason"] = "status_error"
        return res
    if st.returncode != 0:
        res["reason"] = "status_error"
        return res
    if st.stdout.strip():
        res["reason"] = "dirty"
        return res
    wt_head = _git(cwd, "rev-parse", "HEAD")
    if not wt_head:
        res["reason"] = "no_head"
        return res
    if not _is_merged(base, wt_head):
        res["reason"] = "unmerged"
        return res
    cur_br = current_branch(cwd)
    if restorable and (not cur_br or _has_private_files(cwd)):
        res["reason"] = "private_files" if cur_br else "no_branch"
        return res
    if not _removable(cwd):
        res["reason"] = "not_writable"
        return res
    res["branch"] = cur_br
    real_cwd = os.path.realpath(cwd)
    parent = os.path.dirname(real_cwd)
    try:
        rm = subprocess.run(["git", "-C", base, "worktree", "remove", real_cwd],
                            capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        res["reason"] = "remove_error: " + str(e)[:160]
        return res
    if rm.returncode != 0:
        res["reason"] = "remove_failed: " + ((rm.stderr or rm.stdout).strip()[:160] or str(rm.returncode))
        return res
    res["removed_worktree"] = True
    res["reason"] = "ok"
    try:
        root = os.path.realpath(WORKTREES)
        if parent != root and os.path.commonpath([root, parent]) == root:
            os.rmdir(parent)                                    # убрать пустую папку <репо>-<хеш>
    except OSError:
        pass
    if delete_branch and _drop_branch(base, cur_br, active_branches):
        res["removed_branch"] = cur_br
    return res


def gc_worktrees(active_cwds: set[str], archived_owned: dict[str, bool], active_branches: set[str] | None = None,
                 *, min_orphan_age: float = 600.0) -> list[dict]:
    """Сборщик мусора по WORKTREES: убирает чистые и вмерженные worktree архивных/осиротевших сессий."""
    if not os.path.isdir(WORKTREES):
        return []
    root = os.path.realpath(WORKTREES)
    now = time.time()
    cleaned = []
    try:
        repo_dirs = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return []
    for rdir in repo_dirs:
        if not rdir.is_dir(follow_symlinks=False):
            continue
        try:
            wt_entries = sorted(os.scandir(rdir.path), key=lambda e: e.name)
        except OSError:
            continue
        for wt in wt_entries:
            if not wt.is_dir(follow_symlinks=False):
                continue
            real_wt = os.path.realpath(wt.path)
            if real_wt in active_cwds:
                continue
            known_archived = real_wt in archived_owned
            if not known_archived:
                try:
                    if now - wt.stat().st_mtime < min_orphan_age:
                        continue                                # свежий worktree: сессия может ещё создаваться
                except OSError:
                    continue
            del_br = bool(archived_owned.get(real_wt)) or is_auto_worktree_dir(real_wt)
            res = cleanup_worktree(real_wt, delete_branch=del_br, active_branches=active_branches)
            if res["removed_worktree"]:
                cleaned.append(res)
        try:
            os.rmdir(rdir.path)
        except OSError:
            pass
    return cleaned


def resolve(project: str) -> dict | None:
    """id проекта из карточки → карточка; чужой путь не принимаем (только из списка)."""
    if project == "server":
        return home_card()
    if not _known(project):
        return None
    base, key = _split(project)
    if not key:
        return _card(base)
    view = _view(base, key)
    return {**_card_info(base), "id": project, "name": view.get("name") or os.path.basename(base), "view": key,
            "note": view.get("note") or "", "icon": _icon_version(project)}
