"""Сессии Claude Code с сайта (Yune, «Подключения»): живой процесс `claude` на сессию через Claude Agent SDK.

Процесс — тот же Claude Code, что в терминале (`~/.local/bin/claude`, вход по подписке, настройки и скиллы
пользователя): по умолчанию (режим доступа full, bypassPermissions) Claude решает всё сам; «Разрешить?» — только в
режиме ask (ниже). Наружу — ровная лента событий:

  user        сообщение владельца                      text        реплика или ответ Claude (готовый блок)
  tool        вызов тула: tid, name, input (обрезан)
  tool_result итог тула: tid, error, text (обрезан)    question    AskUserQuestion: rid, questions
  answer      ответ владельца на вопрос: rid, answers  secret      запрос ключа (тул расширения): rid, name, purpose, …
  secret_done ключ записан / отказ: rid, ok, …         result      ход закончен: cost, ms, turns, error
  note        служебное («контекст сжат», «остановлено»)  error   ошибка процесса/модели
  file        Claude показал файл (mcp__lozhka__send_file): fid, name, mime, size, caption
  permission  агент просит разрешения (режим «Спрашивать»): rid, name, input (обрезан)
  permit      ответ владельца на просьбу: rid, decision allow | deny | all, text — что сказал агенту вместо
  limit       лимит подписки: status warning (used — доля, resets_at) | rejected (ход упал, text — как написал Claude
              Code) | overage; type — five_hour | seven_day | …
  (у user — files: [{fid, name, mime, size}] — что владелец приложил; Claude получает их пути строкой; auto: resume —
  «продолжай» после лимита или ошибки, текст рисует сайт; у error — code: rate_limit, server_error, … и text как есть)

Мышление в ленту не идёт (владелец, 15.11.2026: мысли — внутри агента, на сайте — только то, что он говорит): Claude
Code получает его скрытым (thinking display omitted) — сводку мышления ни API, ни мост не гоняют.
Исключение — блок мышления с пометкой narration: это фраза агента для человека, её Claude Code иногда отдаёт
блоком мышления (19.12.2026) — в ленту событием text (_is_narration).

Только вживую (в базу не пишутся): delta — текст ответа по мере набора: add — дописанное с позиции at, раз в
DELTA_FULL_SEC — text целиком (подключились посреди ответа — догоняют по нему); status — idle/running/waiting,
context — заполненность контекста, session — карточка сессии изменилась.

Режим доступа сессии (столбец access, меняется в любой момент, сайт — значком под полем; владелец 18.11.2026):
  full — по умолчанию, как было: bypassPermissions, без вопросов;
  ask  — правки и команды — с разрешения владельца: permission_mode default, хук PreToolUse отдаёт изменяющие инструменты
         в can_use_tool (решение «ask» — даже если их разрешают allow-правила настроек), там — карточка на сайте и ожидание,
         как у AskUserQuestion; чтение и поиск — без вопросов; «Разрешить всё в этой сессии» — режим full;
  read — только чтение: хук сразу отказывает изменяющим инструментам (и тем, что разрешены allow-правилами).
Claude Code меняет режим сразу (set_permission_mode живому процессу; хук и can_use_tool читают режим на каждом вызове),
Codex — со следующего хода (codex_session: песочница workspace-write / read-only вместо --dangerously-bypass…).

Права агента (rules.py, столбец rules; сессия, которую сайт открыл от агента Yune): какие файлы читать и писать, какие
команды сам / с вопросом / нельзя. Сайт задаёт их при создании, сменить их нельзя (новые права — новая сессия); хук
решает каждое действие (отказ — заметкой code rule_denied в ленте), режим SDK у такой сессии — default. Режим доступа
действует поверх: «Спрашивать» и «Только чтение» строже прав, «Полный» их не отменяет. Только Claude Code (у Codex хука нет).

Вопрос с вариантами (AskUserQuestion) приходит в can_use_tool даже в bypassPermissions (проверено 04.11.2026) —
ход ждёт ответа владельца с сайта. Местное расширение (extension.py) может добавить свои тулы — например, запрос
ключа в закрытое поле на сайте (события secret / secret_done, ответ — POST /sessions/{id}/secret).

Отложенные сообщения (outbox): написанное, пока агент работает, ждёт конца хода — его можно изменить, отменить или
отправить сразу (Claude Code берёт такое сообщение в идущий ход на следующем шаге, Codex — прерывает ход). Ход
закончился без ошибки — очередь уходит одним сообщением; после «Стоп», ошибки или лимита ждёт владельца.
Лимит подписки: «Продолжить» — сразу, «Продолжить, когда восстановится» — столбец resume_at, срабатывает sweep;
снова упёрлись в лимит — ждём следующего окна сами.

Процесс гаснет после IDLE_CLOSE_SEC тишины; следующее сообщение поднимает его снова с resume (история Claude —
в ~/.claude/projects). Пока у процесса Claude есть фоновые команды (Bash run_in_background: сборка, brew upgrade) — не
гасим: они его дети и умерли бы вместе с ним (19.11.2026: долгий brew upgrade убит молча через 10 минут после хода);
дольше BG_MAX_SEC — гасим и пишем в ленту, что фоновые команды остановлены. Рестарт моста живые ходы обрывает — сессии остаются, продолжаются тем же resume.

Агент сессии — столбец agent: claude (здесь), codex (codex_session.CodexSession) или агент по ACP — Gemini CLI,
OpenCode, Cursor и другие (agents.ACP, acp_session.AcpSession) — та же лента событий. «Продолжить
в другом агенте» (handoff) — новая сессия в том же проекте с выжимкой прежней: сообщения владельца, итоговые ответы,
изменённые файлы; выжимка уходит агенту вместе с первым сообщением (столбец intro), в ленте — событие handoff.
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import json
import logging
import mimetypes
import os
import re
import shutil
import signal
import sqlite3
import time
import uuid
import warnings
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from claude_agent_sdk import (ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, PermissionResultAllow,
                              PermissionResultDeny, create_sdk_mcp_server, tool)
from claude_agent_sdk.types import (AssistantMessage, ResultMessage, StreamEvent, SystemMessage, TextBlock,
                                    ToolResultBlock, ToolUseBlock, UserMessage)
try:                                 # старый SDK без блоков мышления — пересказов тоже нет
    from claude_agent_sdk.types import ThinkingBlock
except ImportError:  # pragma: no cover
    ThinkingBlock = None
try:                                 # мост на ПК может стоять со старым SDK — без событий лимита
    from claude_agent_sdk.types import RateLimitEvent
except ImportError:  # pragma: no cover
    RateLimitEvent = None

from . import agents, envfile, extension, local_models, outside, projects, rewind, yune_plugin
from . import rules as agent_rules

warnings.filterwarnings("ignore", message="can_use_tool will not be invoked")

log = logging.getLogger("claude_bridge")

DATA = os.environ.get("CLAUDE_BRIDGE_DATA") or os.path.expanduser("~/.yune-bridge")
CLI = agents.CLAUDE_CLI
# Процесс claude — ~300 МБ; кеш промпта у API живёт 5 минут, держать процесс дольше — только память (15.11.2026)
IDLE_CLOSE_SEC = 10 * 60
BG_MAX_SEC = 6 * 3600
# Авто-уборка чистых и вмерженных worktree архивных/осиротевших сессий: на старте (первый тик sweep) и раз в час
# (было 6 часов: при сроке простоя 3 часа копия жила бы до 9)
WORKTREE_GC_SEC = max(60, int(os.environ.get("CLAUDE_BRIDGE_WORKTREE_GC_SEC") or 3600))
# У открытой сессии, которая столько молчит, чистый вмерженный worktree тоже убираем (копия репозитория — сотни МБ);
# напишут в неё — Session.ensure_cwd вернёт папку на место. 0 — не убирать. 3 часа (19.12.2026): при сутках копии
# 10–15 задач в день держали 4–5 ГБ и дважды подряд доводили диск сервера до 93%
WORKTREE_IDLE_SEC = int(os.environ.get("CLAUDE_BRIDGE_WORKTREE_IDLE_SEC") or 3 * 3600)
# Облачная проверка /code-review ultra (Session.ultrareview): находки Claude Code присылает в сессию сам (task-notification)
# — пока она идёт, процесс не гасим; дольше этого не ждём (у «claude ultrareview» по умолчанию 45 минут)
REVIEW_MAX_SEC = 60 * 60
# Автосжатие (переключатель «auto_compact», сайт — в окне лимитов): за столько до конца часового кэша подписки простаивающая
# сессия с контекстом от AUTO_COMPACT_MIN_TOKENS сама делает /compact. Порог 100k (владелец 22.11.2026): сжатие — лишний
# вызов с чтением всего контекста, а у 50–70k выжимка с подтянутыми файлами выходит почти того же размера
AUTO_COMPACT_LEAD_SEC = 5 * 60
AUTO_COMPACT_MIN_TOKENS = 100000
DELTA_EVERY_SEC = 0.12
DELTA_FULL_SEC = 3
TRIM = 4000
TRIM_RESULT = 6000
PLUGINS_DIR = os.path.join(DATA, "plugins")       # плагин «yune» сессии: скиллы Yune из каталога сайта (yune_plugin)
FILES_DIR = os.path.join(DATA, "files")           # файлы сессии: присланные владельцем и показанные Claude
MAX_FILE = 50 * 1024 * 1024
DEDUPE_MIN = 100 * 1024                           # мельче — одинаковые копии не ищем

def _model_arg(model: str | None) -> str | None:
    """Модель для Claude Code: его пункт default и пустая — не передаём (он берёт свою), локальная («ollama:имя») — имя
    на её сервере (адрес — окружением процесса, local_models.claude_env), остальное — как в его списке."""
    local = local_models.parse(model)
    if local:
        return local[1]
    return model if model and model != "default" else None


EDIT_TOOLS = ("Edit", "MultiEdit", "Write", "NotebookEdit", "Delete")
# Режим доступа сессии: full — без вопросов (по умолчанию), ask — изменяющее с разрешения владельца, read — только чтение
# auto (владелец 18.11.2026) — режим auto Claude Code: безопасное он выполняет сам, сомнительное — спросит (can_use_tool → карточка)
ACCESS = ("full", "auto", "ask", "read")
SDK_MODE = {"full": "bypassPermissions", "auto": "auto", "ask": "default", "read": "default"}
# Чтение, поиск и служебное — без вопросов в любом режиме. Остальное (Bash, Edit, Write, MultiEdit, NotebookEdit,
# неизвестные и сторонние инструменты) — изменяющее: в «Спрашивать» — карточка, в «Только чтение» — отказ
READ_TOOLS = frozenset({
    "Read", "Glob", "Grep", "LS", "NotebookRead", "WebSearch", "WebFetch", "TodoWrite", "Task", "Agent", "ToolSearch",
    "BashOutput", "TaskOutput", "KillShell", "KillBash", "ListMcpResourcesTool", "ReadMcpResourceTool", "Skill",
    "AskUserQuestion", "EnterPlanMode", "ExitPlanMode",
    "mcp__lozhka__send_file",                                   # показать файл; тулы расширения — extension READ_TOOLS
    "mcp__yune__request_secret",      # ключ — своя карточка с вводом на сайте
    "mcp__yune__agent_propose",       # предложить агента: только предложение, включает пользователь (и в «Только чтение»)
})
# Инструменты MCP по глаголу в имени: get_issue, list_pages, image_list, job_status, fetch_url — чтение
READ_VERBS = frozenset({"get", "list", "read", "search", "find", "fetch", "view", "describe", "status", "guide",
                        "lookup"})


def reads(name: str) -> bool:
    """Инструмент только читает: без вопросов и в «Только чтение»."""
    if name in READ_TOOLS or name in (extension.attr("READ_TOOLS") or ()):
        return True
    if name.startswith("mcp__") and name.count("__") >= 2:
        words = [w for w in re.split(r"[_\-]+", name.split("__", 2)[2].lower()) if w]
        return bool(words) and (words[0] in READ_VERBS or words[-1] in READ_VERBS)
    return False


SECRET_WAKE_SEC = 900       # сколько ждать конца хода, чтобы сказать агенту о сохранённом ключе (_secret_wake)

ACCESS_NOTE = {  # i18n: model
    "full": "[Session access mode: full — edits and commands run without confirmation.]",
    "ask": "[Session access mode: Ask — the owner confirms every file edit and command on the site; if they deny "
           "an action, don't repeat it another way — ask or suggest something else.]",
    "read": "[Session access mode: read-only — file edits and commands are forbidden; read, search, explain and suggest "
            "edits as text.]",
    "auto": "[Session access mode: auto — ordinary edits and commands run on their own, Claude Code checks risky ones "
            "first; if the owner denies one, don't repeat the same action another way.]",
}
DENY_READ = ("Session mode Read-only: the owner has forbidden file edits and commands. Don't try to work around it — "
             "suggest the edit as text.")
DENY_ASK = "The owner denied this action."
DENY_SAID = "The owner denied this action and wrote: {}"
RESUME_GAP = 60                     # автопродолжение — через минуту после обновления лимита
RETRY_SEC = 30 * 60                 # когда обновится, неизвестно (Codex, текст без времени) — пробуем раз в полчаса
RESUME = "The usage limit has reset — continue from where you stopped."
RETRY = "Continue from where you stopped."
RESTART_RESUME = (
    "The bridge restarted unexpectedly mid-turn. Check the current workspace/files/state "
    "(do not redo already completed work) and continue where you left off."
)
RESTART_FIRST_TURN = (
    "[Note: the bridge restarted unexpectedly before this first turn finished. "
    "Check the current workspace/files/state so you do not redo already completed work, and finish the request below.]"
)
RECOVER_MAX_AGE_SEC = 30 * 60       # старше 30 минут после обрыва не дёргаем (например, ноутбук проснулся на другой день)
RECOVER_MAX_ATTEMPTS = 2            # защита от бесконечного цикла падений (например, OOM на одной задаче)
RECOVER_DELAY_SEC = 2.0             # дать мосту и WS-туннелю подняться до рассылки событий
RECOVER_STAGGER_SEC = 1.5           # разносить подъём агентов, чтобы не бить по памяти разом
RESETS_RE = re.compile(r"resets\s+(?:(?P<mon>[A-Za-z]{3})[a-z]*\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?"
                       r"\s*(?P<ap>am|pm)?\s*(?:\((?P<tz>[^)]+)\))?", re.I)
RESETS_IN_RE = re.compile(
    r"(?:resets?|try again|retry|available)\s+in\s+"
    r"(?:(?P<d>\d+)\s*d(?:ays?)?\s*)?"
    r"(?:(?P<h>\d+)\s*h(?:ours?|rs?)?\s*)?"
    r"(?:(?P<m>\d+)\s*m(?:in(?:ute)?s?)?\s*)?"
    r"(?:(?P<s>\d+)\s*s(?:ec(?:ond)?s?)?)?",
    re.I,
)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

APPEND = """
The session runs from the owner's website: they see your replies and steps in the feed and often speak by voice — the
text is transcribed automatically and may contain recognition errors; understand by meaning and ask again only if the
meaning is really unclear.
Questions with options — including yes/no confirmations, approvals, and 2-option choices — only via the AskUserQuestion
tool: on the site and mobile it becomes a card with tappable buttons (ignore any default instruction to skip yes/no questions).
The card shows only the question and its options: put your findings, report or answer in a normal text message before
calling the tool (in the same reply), keep the question itself short, and never refer to an "answer above" you have not
actually written.
When editing Canva designs via Canva MCP (edit-design), always commit changes immediately (finalize="commit") instead of keeping a transaction open (keep_open) while waiting for confirmation — open transactions expire on Canva's servers, and the user can always revert in Canva's Version History or ask for follow-up edits.
{keys}Never print a key's value (no cat/echo/grep on the file that holds it): if a command needs it, take it from the
file (source, $VAR).
To show the owner a file (a screenshot of your work, an image, PDF, archive, log) — use the mcp__lozhka__send_file
tool: images and video appear right in the feed, anything else as a download. Page screenshots — Playwright on this
machine.
{boards}Files the owner sent are at the paths given in the message — open them with Read.
Reply in the language the owner writes in, even if the machine's settings or rules ask for another language.
"""

# Мост на машине пользователя (remote.py): MCP Yune на сайте — {"url": site + "/mcp", "token": "m.<машина>.<ключ машины>"}.
# Инструменты Yune (картинки, видео, музыка, голос…) идут через сайт (его MCP) — обновление доходит до машин
# с выкаткой сайта, мост трогать не нужно. Мост по сокету (server.py) — None.
YUNE_MCP: dict | None = None
# Локальный HTTP моста (remote.py → {"url", "token"}, server.py → {"socket", "token"}): stdio MCP (mcp_stdio.py)
# для ACP-агентов и Codex вызывает POST /sessions/{id}/sendfile, чтобы они умели присылать файлы в ленту, как Claude Code.
LOCAL_BRIDGE: dict | None = None
YUNE_NOTE = ("Yune tools (images, video, music, voice, reading links, presentations, 3D) — mcp__yune__*: they spend "
             "the owner's Yune balance (the machine has a daily limit); files come as links — download them with curl. "
             "Paid tools — only when the owner asks. Yune Projects tools (project_list, project_brief, project_file_put, "
             "project_file_get, project_product, project_link) are free: when the task relates to one of the owner's "
             "Yune projects, save deliverables (research, product images, PDFs, spreadsheets, mockups) into that Yune "
             "project via project_file_put (accepts text, url, media id, or local path on this machine) and group "
             "product assets with project_product. Always state clearly in your reply where each file lives — in a Yune "
             "Project (with /projects/ID link) or locally on this computer (show local files with send_file).\n")
VISUAL_BOARDS_NOTE = (
    "Visual choice boards: whenever creating anything visual or taste-driven (UI, layouts, animations, video, photos, "
    "banners, logos, characters, fonts, color palettes), do not guess taste on a single draft — render each variant "
    "as its own image or video file (e.g., 5 palettes, 7 fonts, 6 logos/characters/UI variants) and send them in one "
    "send_file call with `board={title, mode, multi, items: [{id, label, path}]}`: the site shows them as tiles. "
    "mode `choice` — the owner ticks the variants they like (picks accumulate across boards); mode `feedback` — no "
    "ticks, the owner just looks and marks up what to change. One file — send it without a board. Never draw a grid "
    "of variants into one image: the site does not slice it.\n"
)
BOARD_SCHEMA_NOTE = ("Optional board of variants, one file per variant: {title?, mode? ('choice' — the owner ticks the "
                     "ones they like, default; 'feedback' — no ticks, the owner looks and marks up), multi? (choice: "
                     "several picks, default true), cols? (1–4, layout hint), view? ('grid'|'slide' — 'slide' for big "
                     "full-width variants), items: [{id, label, path}] (2–16 images or videos)}")
SEND_FILE_NOTE = ("To show the owner a file (a screenshot of your work, an image, video, PDF, archive, log) in the "
                  "session feed on the site — use the send_file tool from the lozhka MCP server: images and video "
                  "appear right in the feed, anything else as a download.\n")


def send_file_note(visual_boards: bool = True) -> str:
    return SEND_FILE_NOTE + (VISUAL_BOARDS_NOTE if visual_boards else "")


# ключи — как просить без расширения; расширение со своим тулом ключей отдаёт свой текст (keys_prompt)
KEYS = ("Never ask for keys, tokens or passwords as plain text: tell the owner which env file and variable name to "
        "put them in.\n")


# …и с MCP Yune: закрытое поле в ленте, значение мост пишет в env-файл этой машины (envfile.py)
KEYS_YUNE = ("Never ask for keys, tokens or passwords as plain text: call request_secret (MCP server yune) — the owner "
             "types the value into a closed field on the site, it goes straight into an env file on this machine, and "
             "you get only the path and the variable name.\n")


def keys_note() -> str:
    return KEYS_YUNE if YUNE_MCP else KEYS


def append_prompt(visual_boards: bool = True) -> str:  # i18n: model
    keys = extension.attr("keys_prompt")
    text = (APPEND
            .replace("{keys}", (keys() if keys else "") or keys_note())
            .replace("{boards}", VISUAL_BOARDS_NOTE if visual_boards else ""))
    return text + YUNE_NOTE if YUNE_MCP else text


def yune_mcp_server(session_id: str) -> dict:
    """Сервер MCP Yune для Claude Code: ключ машины и id сессии — сайт по нему знает, какие проекты пользователь
    открыл агенту в этой сессии (розетка «Проекты»: «нельзя» — не видны)."""
    return {"type": "http", "url": YUNE_MCP["url"],
            "headers": {"Authorization": f"Bearer {YUNE_MCP['token']}", "X-Yune-Session": session_id}}


def yune_mcp_file(session_id: str) -> str:
    """Тот же сервер файлом (0600) для --mcp-config: SDK кладёт mcp_servers в командную строку, и ключ машины был виден
    в списке процессов (24.12.2026). Claude Code читает файл при старте — после подключения его удаляют."""
    path = os.path.join(PLUGINS_DIR, f"{session_id}.mcp.json")
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"yune": yune_mcp_server(session_id)}}, f)
    return path


def yune_mcp_stdio_env(session_id: str) -> dict[str, str]:
    """Переменные окружения для stdio-прокси к HTTP MCP Yune (mcp_stdio.py --proxy) — для ACP-агентов без http MCP."""
    cfg = YUNE_MCP or {}
    env = {
        "YUNE_MCP_URL": str(cfg.get("url") or ""),
        "YUNE_MCP_TOKEN": str(cfg.get("token") or ""),
        "YUNE_BRIDGE_SESSION": session_id,
    }
    if cfg.get("resolve"):
        env["YUNE_MCP_RESOLVE"] = str(cfg["resolve"])
    return env


def lozhka_mcp_env(session_id: str) -> dict[str, str]:
    """Переменные окружения для stdio MCP send_file (mcp_stdio.py): адрес или сокет моста, токен и id сессии."""
    cfg = LOCAL_BRIDGE or {}
    env = {"YUNE_BRIDGE_SESSION": session_id}
    if cfg.get("url"):
        env["YUNE_BRIDGE_URL"] = str(cfg["url"])
    if cfg.get("socket"):
        env["YUNE_BRIDGE_SOCK"] = str(cfg["socket"])
    if cfg.get("token"):
        env["YUNE_BRIDGE_TOKEN"] = str(cfg["token"])
    return env


def lozhka_mcp_script() -> str:
    """Прямой путь к mcp_stdio.py: запускается из любой папки проекта (cwd агента), без PYTHONPATH."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_stdio.py")


# Устройство, с которого владелец начал сессию (сайт берёт из User-Agent): строкой перед первым
# сообщением (столбец intro) — один раз, в системную подсказку не идёт, кэш подсказки у всех сессий общий
DEVICE = "[The owner started the session from: {}. Send them video as mp4 (H.264) — Safari doesn't play webm.]\n\n"


def device_note(device) -> str | None:
    device = re.sub(r"[^\w .·()/-]", "", str(device or ""))[:60].strip()
    return DEVICE.format(device) if device else None


SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', project TEXT NOT NULL, project_name TEXT NOT NULL,
    cwd TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL, claude_id TEXT, created REAL NOT NULL,
    updated REAL NOT NULL, archived INTEGER NOT NULL DEFAULT 0, context REAL, cost REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, ts REAL NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_session_idx ON events (session, id);
CREATE TABLE IF NOT EXISTS outbox (
    qid TEXT PRIMARY KEY, session TEXT NOT NULL, ts REAL NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS outbox_session_idx ON outbox (session, ts);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# Столбцы, добавленные позже (SQLite: ADD COLUMN без IF NOT EXISTS — проверяем сами)
COLUMNS = {"agent": "TEXT NOT NULL DEFAULT 'claude'", "intro": "TEXT", "origin": "TEXT", "resume_at": "REAL",
           "access": "TEXT NOT NULL DEFAULT 'full'", "rules": "TEXT",
           # кэш контекста у Anthropic (сайт предлагает сжать, когда он остывает): время последнего запроса хода, срок
           # жизни (подписка — час, ключ API и докупка сверх лимита — 5 минут) и размер контекста в токенах
           "cache_at": "REAL", "cache_ttl": "INTEGER", "ctx_tokens": "INTEGER",
           # «Отложить» на сайте (задачи): автосжатие такую не трогает — владелец к ней пока не вернётся
           "snoozed": "INTEGER NOT NULL DEFAULT 0",
           # ветка сессии в отдельном worktree (сайт: другая или новая ветка в черновике); NULL — папка проекта как есть
           "branch": "TEXT",
           # 1 — ветку создала сама сессия (branch_new / авто-ветка): при удалении чистой/вмерженной можно убрать и ветку
           "branch_owned": "INTEGER NOT NULL DEFAULT 0",
           # timestamp начала активного хода (NULL когда idle/waiting): после падения/рестарта моста позволяет
           # определить прерванные на полуслове сессии и автоматически продолжить их
           "active_turn": "REAL",
           # сколько раз подряд сессию автопродолжали после рестарта без успешного завершения хода (защита от цикла)
           "recover_count": "INTEGER NOT NULL DEFAULT 0"}


class BridgeError(Exception):
    pass


def _cache_fields(usage: dict | None, row: dict) -> dict:
    """Ход прочёл или записал кэш — кэш живёт заново с конца хода; срок — по тому, куда Claude Code писал (1h / 5m).
    Ход без запросов к API (ошибка до запроса) кэш не трогает."""
    usage = usage or {}
    made = usage.get("cache_creation") or {}
    if not (usage.get("cache_read_input_tokens") or usage.get("cache_creation_input_tokens")):
        return {}
    ttl = 3600 if made.get("ephemeral_1h_input_tokens") else 300 if made.get("ephemeral_5m_input_tokens") else row.get("cache_ttl")
    return {"cache_at": time.time(), "cache_ttl": ttl}


async def _ps() -> list[tuple[int, int, int, str]]:
    """(pid, ppid, секунд с запуска, команда) всех процессов; нет ps — пусто."""
    try:
        proc = await asyncio.create_subprocess_exec("ps", "-A", "-o", "pid=,ppid=,etimes=,args=",
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
    except (OSError, asyncio.TimeoutError):
        return []
    rows = []
    for line in out.decode("utf-8", "replace").splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit():
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3]))
    return rows


def _bg_text(args: str) -> str:
    """Сама команда из обёртки Bash Claude Code: «source …/shell-snapshots/… && eval '<команда>' \\< /dev/null && pwd …»."""
    m = re.search(r"eval '(.*)' \\?< /dev/null", args, re.S)
    text = m.group(1).replace("'\"'\"'", "'").replace("'\\''", "'") if m else args
    return " ".join(text.split())[:400]


async def bg_list(client) -> list[dict]:
    """Фоновые команды процесса Claude (Bash run_in_background, Monitor): каждую инструмент запускает обёрткой
    «source ~/.claude/shell-snapshots/… && eval …» — прямой ребёнок CLI с этой строкой и есть команда (серверы MCP —
    без неё). Сайт показывает их строкой «В фоне» и может остановить (bg_kill)."""
    pid = getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None)
    if not pid or os.name == "nt":
        return []
    return [{"pid": p, "secs": secs, "cmd": _bg_text(args)} for p, ppid, secs, args in await _ps()
            if ppid == pid and "shell-snapshots" in args]


async def bg_kill(client, pid: int) -> bool:
    """Остановить фоновую команду: она и всё, что она запустила (дети — раньше), SIGTERM, через 3 с — SIGKILL. Только
    команды этого процесса Claude (bg_list), не любой pid."""
    if pid not in {b["pid"] for b in await bg_list(client)}:
        return False
    rows = await _ps()
    kids: dict[int, list[int]] = {}
    for p, ppid, _, _ in rows:
        kids.setdefault(ppid, []).append(p)
    tree, stack = [], [pid]
    while stack:
        cur = stack.pop()
        tree.append(cur)
        stack.extend(kids.get(cur, []))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in reversed(tree):
            try:
                os.kill(p, sig)
            except (ProcessLookupError, PermissionError):
                pass
        if sig == signal.SIGTERM:
            await asyncio.sleep(3)
    return True


def match_answers(questions: list, answers: dict) -> dict:
    """Ответы сайта → ключи-вопросы ровно как у агента: Claude Code сверяет ответ с вопросом по полному тексту, а
    сайт мог получить его обрезанным (_trim, лимит ключа в server.py) — тогда агент видел «The user did not answer»
    (23.11.2026: вопрос 567 знаков, ключ ответа обрезан до 500). Свой ключ: точный текст → начало текста → по порядку."""
    texts = [str((q or {}).get("question") or "") for q in questions if isinstance(q, dict)]
    out, left = {}, dict(answers or {})
    for text in texts:
        if text in left:
            out[text] = left.pop(text)
            continue
        for key in list(left):
            head = re.split(r"\n…\[(?:ещё |\d+ more)", key, 1)[0]  # хвост _trim — и прежний, русский
            if head and text.startswith(head):
                out[text] = left.pop(key)
                break
    rest = [t for t in texts if t not in out]
    for text, key in zip(rest, list(left)):        # что не сошлось по тексту — по порядку вопросов
        out[text] = left.pop(key)
    out.update(left)
    return out


def _is_narration(block) -> bool:
    """Блок мышления-пересказ: мышление сессия получает скрытым (display omitted — пустой текст), а фразы для человека
    Claude Code иногда присылает таким же блоком с текстом и подписью с меткой «narration» (19.12.2026, Claude Code
    2.1.353). Подпись — base64 protobuf; настоящие мысли (локальные модели присылают их с текстом) помечены «thinking»
    и в ленту не идут — по решению владельца от 15.11.2026."""
    if ThinkingBlock is None or not isinstance(block, ThinkingBlock) or not (block.thinking or "").strip():
        return False
    try:
        return b"narration" in base64.b64decode((block.signature or "") + "==")
    except (ValueError, TypeError):
        return False


def _trim(value, limit: int = TRIM):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"\n…[{len(value) - limit} more chars]"
    if isinstance(value, dict):
        return {k: _trim(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_trim(v, limit) for v in value[:200]]
    return value


def resets_from_text(text: str, now: float | None = None) -> float | None:
    """«You've hit your 5-hour limit · resets 8:40pm (Asia/Tokyo)» / «Resets in 2h8m31s» → unix-время."""
    m_in = RESETS_IN_RE.search(text or "")
    if m_in and any(m_in.group(k) for k in ("d", "h", "m", "s")):
        delta = (int(m_in["d"] or 0) * 86400 + int(m_in["h"] or 0) * 3600
                 + int(m_in["m"] or 0) * 60 + int(m_in["s"] or 0))
        if delta > 0:
            return (now or time.time()) + delta
    m = RESETS_RE.search(text or "")
    if not m:
        return None
    try:
        tz = ZoneInfo(m["tz"].strip()) if m["tz"] else datetime.now().astimezone().tzinfo
    except (KeyError, ValueError):
        tz = datetime.now().astimezone().tzinfo
    hour = int(m["h"]) % 12 + (12 if (m["ap"] or "").lower() == "pm" else 0) if m["ap"] else int(m["h"])
    if hour > 23:
        return None
    base = datetime.fromtimestamp(now or time.time(), tz)
    at = base.replace(hour=hour, minute=int(m["m"] or 0), second=0, microsecond=0)
    if m["mon"] and m["mon"][:3].lower() in MONTHS:
        try:
            at = at.replace(month=MONTHS.index(m["mon"][:3].lower()) + 1, day=int(m["day"]))
        except ValueError:
            return None
        if at < base - timedelta(days=1):
            at = at.replace(year=at.year + 1)
    elif at < base:
        at += timedelta(days=1)
    return at.timestamp()


def _result_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for item in content:
        if isinstance(item, dict):
            if item.get("type") == "text":
                parts.append(item.get("text") or "")
            elif item.get("type") == "image":
                parts.append("[image]")
    return "\n".join(parts)


class Session:
    def __init__(self, bridge: "Bridge", row: dict):
        self.bridge = bridge
        self.row = row
        self.id = row["id"]
        self.client: ClaudeSDKClient | None = None
        self.proc_cost = 0.0            # total_cost_usd Claude Code — накопительный за процесс; ход = разница
        self.reader: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.status = "idle"
        self.pending: dict[str, tuple[str, asyncio.Future]] = {}
        self._answer_files: dict[str, list[dict]] = {}  # файлы, приложенные к живому ответу на вопрос (rid → [file_info])
        self.asks: dict[tuple[str, str], dict] = {}     # ключи, которых ждёт агент: (имя, файл) → {rid, task, waiters}
        self.pay_asks: dict[str, dict] = {}             # платёжные заявки в ленте: id → {rid, task, waiters, released}
        self.last_active = time.monotonic()
        self.live = ""
        self.live_sent = 0.0
        self.live_at = 0                    # сколько текста ответа уже ушло сайту (delta add)
        self.live_full = 0.0
        self.live_tail: asyncio.TimerHandle | None = None
        self.outbox: list[dict] = bridge.outbox(self.id)    # отложенные сообщения: ждут конца хода
        self.stopped = False                # «Стоп» — очередь ждёт владельца, а не уходит сама
        self.turn_failed = False            # ход упал (ошибка, лимит) — очередь тоже ждёт
        self.close_after_turn = False       # закрыть процесс после хода (ошибка входа → перечитать коннекторы)
        self.restart_after_turn = False     # модель сменилась на другой сервер (облако ↔ Ollama ↔ LM Studio) посреди хода
        self.compacted = False              # в ходе было сжатие контекста (compact_boundary)
        self.auto_resume = False            # ход запущен автопродолжением: снова лимит — ждём следующего окна
        self.limit_reset: float | None = None
        self.access_told: str | None = None     # режим доступа, о котором агент уже знает в этом процессе моста
        self.shells: dict[str, dict] = {}       # «!» с сайта: идущие команды владельца (shid → процесс)
        self.shell_ctx: list[dict] = []         # их итоги — агенту вместе со следующим сообщением владельца
        self._term: dict | None = None          # живой PTY-терминал шторки Workspace (отдельно от ленты чата)
        self.review: dict | None = None         # идущая облачная проверка (ultrareview): {task, until, url}
        self.agents: dict[str, dict] = {}       # идущие задачи агентов (Agent/Task: суб- и фоновые) — «В фоне»

    steer = True                            # сообщение посреди хода агент берёт на следующем шаге (у Codex — нет)
    access_notes = ACCESS_NOTE              # о режиме доступа — агенту (у Codex — про песочницу)
    access_modes = ACCESS                   # какие режимы показать на сайте (старые мосты поля не шлют — три прежних)

    # ── карточка и события ──────────────────────────────────────────────────

    def _track_task(self, kind: str, data: dict) -> None:
        """Задачи агентов процесса Claude (инструмент Agent/Task: субагенты и фоновые агенты) — для строки «В фоне» на
        сайте. Фоновые команды Bash сюда не идут: их видно по процессам (bg_list) и там же их останавливают."""
        tid = str(data.get("task_id") or "")
        if not tid:
            return
        status = data.get("status") or (data.get("patch") or {}).get("status")
        if kind == "task_started":
            kind_of = str(data.get("task_type") or "")
            if "agent" not in kind_of and kind_of != "local_workflow":
                return
            self.agents[tid] = {"id": tid, "tool_use_id": str(data.get("tool_use_id") or "")[:120],
                                "title": " ".join(str(data.get("description") or "").split())[:300],
                                "now": "", "tool": "", "tools": 0, "tokens": 0, "started": time.time()}
            return
        task = self.agents.get(tid)
        if not task:
            return
        if status in ("completed", "failed", "stopped", "killed"):
            self.agents.pop(tid, None)
            return
        if kind == "task_progress":
            if not task.get("tool_use_id") and data.get("tool_use_id"):
                task["tool_use_id"] = str(data.get("tool_use_id") or "")[:120]
            now = " ".join(str(data.get("description") or "").split())[:300]
            if now and now != task["title"]:
                task["now"] = now
            task["tool"] = str(data.get("last_tool_name") or task["tool"])[:80]
            usage = data.get("usage") or {}
            task["tools"] = int(usage.get("tool_uses") or task["tools"])
            task["tokens"] = int(usage.get("total_tokens") or task["tokens"])

    def agents_public(self) -> list[dict]:
        """Идущие задачи агентов — сайту: что делает, последний инструмент, сколько шагов, сколько идёт."""
        if not self.client:
            return []
        now = time.time()
        return [{**{k: v for k, v in a.items() if k != "started"}, "secs": int(now - a["started"])}
                for a in self.agents.values()]

    async def stop_agent(self, tid: str) -> bool:
        """Остановить задачу агента (как TaskStop в Claude Code)."""
        if not self.client or tid not in self.agents:
            return False
        await self.client.stop_task(tid)
        return True

    async def bg_stop_many(self, items: list) -> list[dict]:
        """Owner stopped background tasks from the site: one click, several clicks within 3 s or «Stop all» — the site
        sends them in one request. Kill them together and tell the agent once, before the kills: otherwise every kill
        reaches it as «failed, exit code 144», it takes that for a crash and runs the command again (13.12.2026).
        The note goes straight into the running turn (or starts one); the kill notifications land in the same turn."""
        if not self.client:
            return []
        shells = {b["pid"]: b["cmd"] for b in await bg_list(self.client)}
        plan: list[tuple[dict, str]] = []
        for it in items[:20]:
            if not isinstance(it, dict):
                continue
            if it.get("task"):
                tid = str(it["task"])[:200]
                if tid in self.agents:
                    what = str((self.agents[tid] or {}).get("title") or "")[:200]
                    plan.append(({"task": tid}, f"background agent {tid}" + (f" ({what})" if what else "")))
                continue
            try:
                pid = int(it.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid in shells:
                plan.append(({"pid": pid, "cmd": str(it.get("cmd") or shells[pid])[:200]},
                             f"`{shells[pid][:300]}`"))
        if not plan:
            return []
        note = ("The owner stopped these background tasks themselves from the site:\n"
                + "\n".join(f"- {label}" for _x, label in plan)
                + "\nThis is not a failure: do not restart them unless the owner asks. "
                  "Their «failed / killed» notifications are expected.")
        try:
            await self.client.query(note)
        except Exception as e:  # noqa: BLE001
            log.info("[%s] bg stop note: %s", self.id, e)
        jobs = [self.stop_agent(x["task"]) if "task" in x else bg_kill(self.client, x["pid"]) for x, _l in plan]
        done = []
        for (x, _l), ok in zip(plan, await asyncio.gather(*jobs, return_exceptions=True)):
            if ok is True:
                done.append(x)
                if "pid" in x:
                    self._event({"kind": "note", "code": "bg_killed", "text": x["cmd"]})
        return done

    def public(self) -> dict:
        r = self.row
        # пустое название — пустым: подпись «Новая сессия» ставит сайт на языке витрины
        return {"id": r["id"], "title": r["title"] or "", "project": r["project"],
                "project_name": r["project_name"], "cwd": r["cwd"], "model": r["model"], "effort": r["effort"],
                "branch": r.get("branch"),
                "agent": r.get("agent") or "claude", "origin": r.get("origin"),
                "created": r["created"], "updated": r["updated"], "context": r["context"], "cost": r["cost"],
                "cache_at": r.get("cache_at"), "cache_ttl": r.get("cache_ttl"), "ctx_tokens": r.get("ctx_tokens"),
                # автосжатие моста включено — сайт не зовёт «Сжать» руками
                "auto_compact": self.bridge.auto_compact if (r.get("agent") or "claude") == "claude" else None,
                "status": self.status, "live": bool(self.client),
                "pending": [{"rid": rid, "kind": kind} for rid, (kind, _f) in self.pending.items()],
                "queue": [{"qid": q["qid"], "ts": q["ts"], "text": q["text"], "files": q.get("files_info") or [],
                           "parts": [t for t in q.get("parts") or [] if t] or None, "hold": bool(q.get("hold"))} for q in self.outbox],
                "resume_at": r.get("resume_at"), "steer": self.steer,
                # режим доступа: поле есть — мост умеет режимы (сайт показывает значок под полем; старые мосты — без него)
                "access": self.access, "access_modes": list(self.access_modes),
                "shell": True,                  # мост умеет «!» — команду владельца в терминале (shell); старые — без поля
                # права агента (rules.py): есть — сессия идёт от агента Yune, мост проверяет каждое действие
                "rules": self.rules,
                # идёт облачная проверка /code-review ultra: находки придут в сессию сами (ultrareview)
                "review": ({"url": self.review.get("url"), "until": self.review["until"]}
                           if getattr(self, "review", None) else None)}

    @property
    def rules(self) -> dict | None:
        raw = self.row.get("rules")
        if not raw:
            return None
        try:
            return agent_rules.clean(json.loads(raw))
        except ValueError:
            return None

    def _sdk_mode(self) -> str:
        """Режим SDK: у сессии с правами агента — default (каждое действие решает хук), иначе — по режиму доступа."""
        return "default" if self.rules else SDK_MODE[self.access]

    @property
    def access(self) -> str:
        return self.row.get("access") if self.row.get("access") in ACCESS else "full"

    def _event(self, data: dict) -> None:
        if data.get("kind") == "error" or (data.get("kind") == "limit" and data.get("status") == "rejected"):
            self.turn_failed = True
        self.bridge.add_event(self.id, data)

    def _live(self, data: dict) -> None:
        self.bridge.publish({"session": self.id, **data})

    def _set_status(self, status: str) -> None:
        if status == "running" and self.pending:
            status = "waiting"
        if status != self.status:
            self.status = status
            self._live({"kind": "status", "status": status})
            if not getattr(self.bridge, "shutting_down", False):
                val = time.time() if status == "running" else None
                if self.row.get("active_turn") != val:
                    self.row["active_turn"] = val
                    self.bridge.db.execute("UPDATE sessions SET active_turn = ? WHERE id = ?", (val, self.id))

    async def ensure_cwd(self) -> None:
        """Папку простаивавшей сессии могла убрать уборка worktree — вернуть до запуска процесса или команды."""
        self.last_active = time.monotonic()
        async with self.bridge.wt_lock:
            if not projects.is_missing_worktree(self.row.get("cwd")):
                return
            try:
                await asyncio.to_thread(projects.restore_worktree, self.row["project"], self.row["cwd"],
                                        self.row.get("branch"))
            except ValueError as e:
                raise BridgeError(str(e)) from None
            log.info("[%s] restored worktree %s", self.id, self.row["cwd"])

    # ── процесс claude ──────────────────────────────────────────────────────

    def _host_tools(self) -> list:
        tools = extension.attr("tools")
        return list(tools(self)) if tools else []

    # ── доска вариантов (владелец 12.12.2026): файл на каждый вариант, сайт ничего не режет ───────────────────────────
    # Раньше агент присылал одну картинку-сетку, а сайт резал её на cols×rows — сетки с заголовком и полями резались
    # поперёк, а пометки к вырезанной плитке не прикладывались. Теперь у каждого варианта свой файл; один файл — без доски.
    # mode: choice — выбор галочками (как было), feedback — только смотреть и оставлять пометки, без галочек
    BOARD_MAX = 16

    def _local_path(self, raw: str) -> str:
        path = os.path.expanduser(str(raw or "").strip())
        return path if os.path.isabs(path) else os.path.join(self.row["cwd"], path)

    def file_event(self, path: str, caption: str, raw_board=None) -> tuple[dict, str]:
        """Событие «файл» для ленты (send_file): один файл или доска из файлов. Возвращает (событие, ответ агенту)."""
        caption = str(caption or "")[:1000]
        board = raw_board if isinstance(raw_board, dict) else None
        items = [it for it in (board or {}).get("items") or [] if isinstance(it, dict)] if board else []
        if board and not any(str(it.get("path") or "").strip() for it in items):
            raise BridgeError("board takes one file per option: board.items = [{id, label, path}, …] — render every "
                              "variant as its own image or video file; the site no longer slices a grid image")
        with_path = [it for it in items if str(it.get("path") or "").strip()][:self.BOARD_MAX]
        if len(with_path) < 2:
            # один вариант — это просто файл: доска не нужна
            single = (with_path[0].get("path") if with_path else "") or path
            if not str(single or "").strip():
                raise BridgeError("empty path")
            info = self.bridge.store_file(self.id, self._local_path(single))
            info.pop("path", None)
            note = " (one file — sent without a board)" if board else ""
            return {"kind": "file", **info, "caption": caption}, f"The owner sees {info['name']} in the feed.{note}"
        clean = []
        for idx, it in enumerate(with_path):
            info = self.bridge.store_file(self.id, self._local_path(it["path"]))
            info.pop("path", None)
            cid = str(it.get("id") if it.get("id") is not None else idx + 1).strip()[:24] or str(idx + 1)
            clean.append({"id": cid, "label": str(it.get("label") or "").strip()[:80], **info})
        out: dict = {"mode": "feedback" if str(board.get("mode") or "").strip().lower() == "feedback" else "choice",
                     "items": clean}
        if board.get("title"):
            out["title"] = str(board["title"]).strip()[:120]
        if "multi" in board:
            out["multi"] = bool(board["multi"])
        try:
            if board.get("cols"):
                out["cols"] = max(1, min(4, int(board["cols"])))
        except (TypeError, ValueError):
            pass
        view = str(board.get("view") or "").strip().lower()
        if view in ("grid", "slide"):
            out["view"] = view
        first = {k: clean[0][k] for k in ("fid", "name", "mime", "size") if k in clean[0]}
        ev = {"kind": "file", **first, "caption": caption, "board": out}
        return ev, f"The owner sees a board of {len(clean)} options ({out['mode']}) in the feed."

    def _file_tool(self):
        schema = {"type": "object",
                  "properties": {"path": {"type": "string", "description": "Absolute path to the file on this machine "
                                          "(not needed when board.items carry the files)"},
                                 "caption": {"type": "string", "description": "Caption for the owner, in their language; may be empty"},
                                 "board": {"type": "object", "description": BOARD_SCHEMA_NOTE}}}

        @tool("send_file", "Show the owner a file from this machine in the session feed on the site: images and video "
              "right in the feed, anything else as a download. Up to 50 MB. The file is copied, the original can keep "
              "changing. Several variants to compare (fonts, palettes, logos, photos, characters, UI, animations) — "
              "pass `board` with one file per variant instead of `path`.", schema)
        async def send_file(args):
            try:
                ev, reply = await asyncio.to_thread(self.file_event, str(args.get("path") or ""),
                                                    str(args.get("caption") or ""), args.get("board"))
            except (OSError, BridgeError) as e:
                return {"content": [{"type": "text", "text": f"File not sent: {e}"}], "is_error": True}
            self._event(ev)
            return {"content": [{"type": "text", "text": reply}]}

        return send_file

    # ── другие агенты этой машины (владелец 25.11.2026, как в T3 Code) ─────────────────────────────────────────────
    # Claude Code поручает задачу Codex, Antigravity (Gemini), OpenCode… — та же машина и тот же проект: мост заводит
    # отдельную сессию того агента (её видно на сайте своей строкой, с логотипом агента), шлёт ей задание и ждёт конца
    # хода; ответ агента — результатом инструмента. В ленте Claude Code — карточка со ссылкой на сессию-поручение, в
    # ней — ссылка обратно. Поручения из поручения не даём (один уровень)
    def _agent_tools(self) -> list:
        if str(self.row.get("origin") or "").startswith("sub:"):
            return []
        names = ", ".join(f"{a} ({n})" for a, n in agents.NAMES.items())
        run_schema = {"type": "object", "properties": {
            "agent": {"type": "string", "enum": list(agents.NAMES), "description": f"Agent on this machine: {names}"},
            "prompt": {"type": "string", "description": "The task for the agent — self-contained: it does not see this "
                       "conversation. Same project folder as yours."},
            "session_id": {"type": "string", "description": "Continue an earlier delegated session (id from a previous "
                           "agent_run) instead of starting a new one"},
            "title": {"type": "string", "description": "Short title of the delegated session, in the owner's language"},
            "model": {"type": "string", "description": "Model id of that agent; empty — its default"},
            "branch": {"type": "string", "description": "Git branch for the delegated session. Empty — your folder and "
                       "branch. An existing branch — it works in its own git worktree of that branch (your folder is not "
                       "touched). With new_branch — a new branch from your current HEAD, in its own worktree"},
            "new_branch": {"type": "boolean", "description": "Create `branch` as a new branch (\"do it in a new branch\")"},
            "wait": {"type": "boolean", "description": "Wait for the answer (default true). false — return the session "
                     "id at once; collect the answer later with agent_result"},
            "timeout_minutes": {"type": "number", "description": "How long to wait, 1–120 (default 30); still running "
                                "after that — use agent_result"}},
            "required": ["prompt"]}
        result_schema = {"type": "object", "properties": {
            "session_id": {"type": "string"},
            "timeout_minutes": {"type": "number", "description": "How long to wait for the current turn, 0–120 (default 10)"}},
            "required": ["session_id"]}

        def text(t: str, err: bool = False) -> dict:
            return {"content": [{"type": "text", "text": t}], **({"is_error": True} if err else {})}

        def last_event_id(sid: str) -> int:
            row = self.bridge.db.execute("SELECT MAX(id) AS n FROM events WHERE session = ?", (sid,)).fetchone()
            return int(row["n"] or 0)

        async def wait_turn(child, mark: int, minutes: float) -> dict:
            """Конец хода сессии-поручения (событие result после mark) → {done, answer, error}."""
            stop = time.monotonic() + max(0.0, min(120.0, minutes)) * 60
            while True:
                rows = self.bridge.db.execute("SELECT data FROM events WHERE session = ? AND id > ? ORDER BY id",
                                              (child.id, mark)).fetchall()
                answer, error, done = "", "", False
                for row in rows:
                    ev = json.loads(row["data"])
                    if ev.get("parent"):
                        continue
                    if ev.get("kind") == "text":
                        answer = ev.get("text") or answer
                    elif ev.get("kind") == "error":
                        error = ev.get("text") or ev.get("code") or "error"
                    elif ev.get("kind") == "result":
                        done = True
                if done or time.monotonic() >= stop or not self.bridge._row(child.id):
                    return {"done": done, "answer": answer, "error": error}
                await asyncio.sleep(1.5)

        def report(child, got: dict) -> dict:
            name = agents.NAMES.get(child.row.get("agent") or "", "agent")
            if child.row.get("branch") and child.row.get("branch") != self.row.get("branch"):   # где его правки
                name += f" (branch {child.row['branch']}, folder {child.row['cwd']})"
            if not got["done"]:
                return text(f"{name} is still working (session {child.id}). Call agent_result with this session_id later.")
            if got["error"] and not got["answer"]:
                return text(f"{name} failed (session {child.id}): {got['error']}", True)
            return text(f"{name} answered (session {child.id}; the owner can open it on the site):\n\n"
                        + _trim(got["answer"] or "(no text answer)", 30000))

        @tool("agent_run", "Delegate a task to another coding agent on this machine (Codex, Gemini/Antigravity, OpenCode, "
              "another Claude Code…) in the same project, like sub-agents in T3 Code. The bridge opens a separate session "
              "of that agent (the owner sees it on the site), sends the prompt, waits for the end of its turn and returns "
              "its final answer. Several calls in parallel run in parallel. branch / new_branch — run it on another or a "
              "new git branch in its own worktree (\"do it in a new branch\").", run_schema)
        async def agent_run(args):
            prompt = str(args.get("prompt") or "").strip()
            if not prompt:
                return text("Empty prompt", True)
            try:
                if args.get("session_id"):
                    child = self.bridge.get(str(args["session_id"]))
                    if child.row.get("origin") != "sub:" + self.id:
                        return text("Not a session delegated from this one", True)
                else:
                    agent = str(args.get("agent") or "")
                    if agent not in agents.NAMES:
                        return text("Unknown agent; one of: " + ", ".join(agents.NAMES), True)
                    # своя ветка — своя папка worktree (новая — от HEAD этой сессии); без ветки — в той же папке
                    branch, tree = str(args.get("branch") or "").strip() or None, None
                    if branch:
                        try:
                            tree = await asyncio.to_thread(projects.branch_dir, self.row["project"], branch,
                                                           bool(args.get("new_branch")), self.row["cwd"])
                        except ValueError as e:
                            return text(f"Not started: {e}", True)
                    child = self.bridge.create(self.row["project"], str(args.get("model") or "") or None, None, agent,
                                               origin="sub:" + self.id, access=self.access,
                                               branch=branch or self.row.get("branch"), cwd=tree or self.row["cwd"],
                                               branch_owned=bool(branch and args.get("new_branch")))
                    title = " ".join(str(args.get("title") or prompt).split())[:70]
                    self.bridge.update(child.id, title=title)
                    self.bridge.add_event(child.id, {"kind": "note", "code": "subtask_from", "to": self.id,
                                                     "agent": "claude", "title": self.row["title"] or "",
                                                     "text": f"Task from Claude Code: “{self.row['title'] or 'New session'}”"})
                    self._event({"kind": "note", "code": "subtask", "to": child.id, "agent": agent, "title": title,
                                 "text": f"Task for {agents.NAMES[agent]}: “{title}”"})
                mark = last_event_id(child.id)
                await child.send(prompt, mode="now" if child.status == "idle" else "later")
            except BridgeError as e:
                return text(f"Not started: {e}", True)
            except Exception as e:                     # агент не запустился (не вошёл, нет программы) — сказать Claude
                log.exception("agent_run")
                return text(f"Not started: {e}", True)
            if args.get("wait") is False:
                where = f", branch {child.row['branch']} in {child.row['cwd']}" if child.row.get("branch") else ""
                return text(f"Started: session {child.id} ({agents.NAMES.get(child.row.get('agent') or '', '')}{where}). "
                            "Collect the answer with agent_result.")
            return report(child, await wait_turn(child, mark, float(args.get("timeout_minutes") or 30)))

        @tool("agent_result", "Answer of a session started with agent_run: waits for its current turn to end (up to "
              "timeout_minutes) and returns the agent's last answer.", result_schema)
        async def agent_result(args):
            try:
                child = self.bridge.get(str(args.get("session_id") or ""))
            except BridgeError as e:
                return text(str(e), True)
            if child.row.get("origin") != "sub:" + self.id:
                return text("Not a session delegated from this one", True)
            # ответ последнего хода: от последнего сообщения (user) — дальше
            row = self.bridge.db.execute("SELECT MAX(id) AS n FROM events WHERE session = ? AND data LIKE '%\"kind\": \"user\"%'",
                                         (child.id,)).fetchone()
            mark = int(row["n"] or 0)
            minutes = args.get("timeout_minutes")
            return report(child, await wait_turn(child, mark, 10.0 if minutes is None else float(minutes)))

        return [agent_run, agent_result]

    mcp_file = ""           # --mcp-config с ключом машины — только на время старта процесса (_ensure)

    def _options(self) -> ClaudeAgentOptions:
        r = self.row
        # локальная модель (Ollama, LM Studio): тот же Claude Code с адресом API локального сервера, без облачного входа;
        # мышление — как решит сервер модели (adaptive и уровни — параметры облачного API)
        local = local_models.is_local(r["model"])
        extra = {"chrome": None} if self.bridge.chrome else {}
        if not self.rules:
            # без флага Claude Code отказывает set_permission_mode("bypassPermissions") для сессии, стартовавшей в
            # default/auto; сам по себе bypass он не включает, но позволяет поднять режим на ходу без рассинхрона
            extra["allow-dangerously-skip-permissions"] = None
        if self.mcp_file:
            extra["mcp-config"] = self.mcp_file
        return ClaudeAgentOptions(
            cli_path=CLI, cwd=r["cwd"], model=_model_arg(r["model"]), effort=None if local else r["effort"] or None,
            env=local_models.claude_env(r["model"]),
            permission_mode=self._sdk_mode(), can_use_tool=self._can_use_tool,
            # режим доступа — на каждом вызове инструмента (меняется посреди сессии без перезапуска процесса)
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[self._pre_tool])]},
            # тулы местного расширения (extension.py) — рядом с «показать файл»
            # раскладку по соседним сессиям (open_sessions) владелец отключил 16.11.2026: по замеру почти не окупается
            mcp_servers={"lozhka": create_sdk_mcp_server("lozhka", tools=self._host_tools()
                                                         + [self._file_tool()] + self._agent_tools())},
            include_partial_messages=True, setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code", "append": append_prompt(self.visual_boards)},
            # мышление — скрытым: на сайт его не шлём, сводку (по-английски) незачем и получать (15.11.2026)
            thinking=None if local else {"type": "adaptive", "display": "omitted"},
            # строка потока больше 1 МБ (снимок экрана в ответе инструмента) роняла чтение по умолчанию (14.11.2026)
            max_buffer_size=64 * 1024 * 1024,
            # Claude в Chrome (переключатель машины в окне лимитов, владелец 20.11.2026): без флага сессия Chrome не видит,
            # даже когда расширение стоит; действует с нового процесса
            extra_args=extra,
            # скиллы Yune — плагином «yune» (yune:<имя>): имя и описание, текст — инструментом skill (yune_plugin)
            plugins=[{"type": "local", "path": self.plugin_dir}] if getattr(self, "plugin_dir", None) else [],
            resume=r["claude_id"] or None, stderr=lambda line: log.debug("[%s] %s", self.id, line))

    async def _ensure(self) -> None:
        async with self.lock:
            if self.client:
                return
            await self.ensure_cwd()
            if YUNE_MCP:                    # каталог сайта на момент старта процесса; нет ответа — без плагина
                self.plugin_dir = await asyncio.to_thread(yune_plugin.build, YUNE_MCP, self.id, PLUGINS_DIR)
                self.mcp_file = yune_mcp_file(self.id)
            try:
                client = ClaudeSDKClient(self._options())
                await client.connect()
            finally:
                if self.mcp_file:
                    os.remove(self.mcp_file)
                    self.mcp_file = ""
            agents.remember_claude(((await client.get_server_info()) or {}).get("models") or [])
            self.client = client
            self.proc_cost = 0.0
            self.reader = asyncio.create_task(self._read(client))
            self._live({"kind": "session", "session": self.public()})

    async def close(self) -> None:
        async with self.lock:
            self.close_after_turn = False
            self.restart_after_turn = False
            client, self.client = self.client, None
            reader, self.reader = self.reader, None
            if reader:
                reader.cancel()
            for kind, fut in self.pending.values():
                if kind != "payment" and not fut.done():       # заявку решает владелец, а не закрытие процесса
                    fut.set_result(None)
            if client:
                try:
                    await client.disconnect()
                except Exception as e:  # noqa: BLE001
                    log.info("[%s] disconnect: %s", self.id, e)
        self._set_status("idle")
        self._live({"kind": "session", "session": self.public()})

    async def _read(self, client: ClaudeSDKClient) -> None:
        try:
            async for msg in client.receive_messages():
                self.last_active = time.monotonic()
                try:
                    self._handle(msg)
                except Exception:  # noqa: BLE001
                    log.exception("[%s] handle %s", self.id, type(msg).__name__)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            if self.client is not client:
                return
            log.warning("[%s] reader: %s", self.id, e)
            self._event({"kind": "error", "code": "process", "text": str(e)[:500]})
        if self.client is not client:       # закрыл close() — процесс гасит он; второй disconnect падал на None.returncode
            return
        self.client = None
        self.reader = None
        self.agents.clear()
        self._set_status("idle")
        self._live({"kind": "session", "session": self.public()})
        # Чтение кончилось — процесс claude гасим: иначе он жил дальше без нас, доделывал ход втёмную (сообщение,
        # отправленное в идущий ход, — тоже), а следующее сообщение поднимало второй процесс на ту же беседу (14.11.2026)
        try:
            await client.disconnect()
        except Exception as e:  # noqa: BLE001
            log.info("[%s] disconnect: %s", self.id, e)

    def _delta_emit(self) -> None:
        if self.live_tail:
            self.live_tail.cancel()
            self.live_tail = None
        if self.live_at >= len(self.live):
            return
        now = time.monotonic()
        self.live_sent = now
        # дописанное, а не весь текст каждые 0,12 с; первый кусок и раз в 3 с — целиком
        if now - self.live_full >= DELTA_FULL_SEC or self.live_at == 0:
            self.live_full = now
            self._live({"kind": "delta", "text": self.live})
        else:
            self._live({"kind": "delta", "add": self.live[self.live_at:], "at": self.live_at})
        self.live_at = len(self.live)

    def _delta_push(self, chunk: str) -> None:
        if not chunk:
            return
        self.live += chunk
        if time.monotonic() - self.live_sent >= DELTA_EVERY_SEC:
            self._delta_emit()
        elif not self.live_tail:
            self.live_tail = asyncio.get_running_loop().call_later(DELTA_EVERY_SEC, self._delta_emit)

    def _delta_reset(self) -> None:
        if self.live_tail:
            self.live_tail.cancel()
            self.live_tail = None
        self.live, self.live_at, self.live_sent, self.live_full = "", 0, 0.0, 0.0

    def _handle(self, msg) -> None:
        if isinstance(msg, StreamEvent):
            if msg.parent_tool_use_id:
                return
            ev = msg.event or {}
            kind = ev.get("type")
            if kind == "message_start":
                self._set_status("running")
            elif kind == "content_block_start" and (ev.get("content_block") or {}).get("type") == "text":
                self._delta_reset()
            elif kind == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                self._delta_push(ev["delta"].get("text") or "")
            return
        if RateLimitEvent is not None and isinstance(msg, RateLimitEvent):
            self._rate_limit(msg.rate_limit_info)
            return
        if isinstance(msg, AssistantMessage) and msg.error and not msg.parent_tool_use_id:
            # Ошибка API — текстом от Claude Code («You've hit your 5-hour limit · resets 8:40pm»): не ответом, а
            # событием с кодом — сайт рисует карточку с кнопками
            text = " ".join(b.text for b in msg.content if isinstance(b, TextBlock)).strip()
            self._api_error(str(msg.error), text)
            return
        if isinstance(msg, AssistantMessage):
            self._set_status("running")
            parent = msg.parent_tool_use_id
            msg_uuid = getattr(msg, "uuid", None)
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    self._event({"kind": "text", "text": block.text, "parent": parent,
                                 **({"uuid": msg_uuid} if msg_uuid else {})})
                    if not parent:
                        self._delta_reset()
                elif _is_narration(block):
                    # пересказ для человека: Claude Code иногда отдаёт промежуточную фразу («Освободил 2 ГБ, дальше
                    # смотрю…») блоком мышления с пометкой narration — это речь агента, не мысли; в ленту текстом
                    self._event({"kind": "text", "text": block.thinking.strip(), "parent": parent,
                                 **({"uuid": msg_uuid} if msg_uuid else {})})
                elif isinstance(block, ToolUseBlock):
                    self._event({"kind": "tool", "tid": block.id, "name": block.name, "input": _trim(block.input),
                                 "parent": parent, **({"uuid": msg_uuid} if msg_uuid else {})})
            if msg.error:
                self._event({"kind": "error", "code": str(msg.error), "text": ""})
            return
        if isinstance(msg, UserMessage):
            msg_uuid = getattr(msg, "uuid", None)
            if isinstance(msg.content, list):
                for block in msg.content:
                    if isinstance(block, ToolResultBlock):
                        self._event({"kind": "tool_result", "tid": block.tool_use_id, "error": bool(block.is_error),
                                     "text": _trim(_result_text(block.content), TRIM_RESULT),
                                     "parent": msg.parent_tool_use_id,
                                     **({"uuid": msg_uuid} if msg_uuid else {})})
            return
        if isinstance(msg, SystemMessage):
            if msg.subtype == "init":
                claude_id = (msg.data or {}).get("session_id")
                if claude_id and claude_id != self.row["claude_id"]:
                    self.bridge.update(self.id, claude_id=claude_id)
            elif msg.subtype == "compact_boundary":
                self.compacted = True
                self._event({"kind": "note", "code": "compacted", "text": "Context compacted"})   # text — старым сайтам
            elif msg.subtype in ("task_started", "task_progress", "task_notification", "task_updated"):
                self._track_task(msg.subtype, msg.data or {})
            if msg.subtype in ("task_notification", "task_updated") and self.review:
                data = msg.data or {}
                status = data.get("status") or (data.get("patch") or {}).get("status")
                if data.get("task_id") == self.review.get("task") and status in ("completed", "failed", "stopped", "killed"):
                    log.info("[%s] ultrareview %s", self.id, status)
                    self.review = None
                    self._live({"kind": "session", "session": self.public()})
            return
        if isinstance(msg, ResultMessage):
            self.live = ""
            if msg.session_id and msg.session_id != self.row["claude_id"]:
                self.bridge.update(self.id, claude_id=msg.session_id)
            # total_cost_usd — сумма за весь процесс Claude Code (0.53 → 5.04 → 5.43), не за ход: прежде её прибавляли
            # к стоимости сессии на каждом ходе. Ход — разница с прошлым итогом (меньше — процесс новый)
            total = msg.total_cost_usd or 0.0
            turn_cost = total - self.proc_cost if total >= self.proc_cost else total
            self.proc_cost = total
            # локальная модель бесплатна: Claude Code считает её ход по ценам облака незнакомой модели
            cost = 0.0 if local_models.is_local(self.row["model"]) else turn_cost
            # ход из одного /compact (0 шагов): Claude Code ещё отдаёт размер и кэш прежнего контекста — сайт снова звал
            # «Сжать 66k», автосжатие ждало старый срок. Сжатого ещё нет ни в кэше, ни в замере — до следующего хода пусто.
            # Сжатие посреди хода (контекст кончился) — после него были запросы, замер верный
            compacted = self.compacted and not msg.num_turns
            self.compacted = False
            cache = {"cache_at": None, "context": None, "ctx_tokens": None} if compacted else _cache_fields(msg.usage, self.row)
            self.bridge.update(self.id, cost=(self.row["cost"] or 0) + cost, **cache)
            reason = getattr(msg, "terminal_reason", None) or ""
            self._event({"kind": "result", "cost": cost, "cum": total, "ms": msg.duration_ms, "turns": msg.num_turns,
                         "error": bool(msg.is_error), "errors": (msg.errors or [])[:5],
                         "status": getattr(msg, "api_error_status", None),
                         "stopped": reason.startswith("aborted") or None})
            self._set_status("idle")
            if compacted:
                self._live({"kind": "context", "percent": None, "total": None})
            else:
                asyncio.create_task(self._context())
            asyncio.create_task(self._after_turn())

    # ── лимит подписки и ошибки API ────────────────────────────────────────

    def _rate_limit(self, info) -> None:
        """Состояние лимита от Claude Code: в мост (общий на все сессии — лимит у аккаунта), предупреждение — в ленту
        один раз на окно лимита."""
        kind = info.rate_limit_type or "five_hour"
        state = {"status": info.status, "type": kind, "resets_at": info.resets_at, "used": info.utilization,
                 "overage": info.overage_status}
        self.bridge.limit_state(kind, state)
        if info.status == "rejected" and info.overage_status == "allowed":
            status = "overage"                  # подписка кончилась, а работа идёт за доплату
        elif info.status == "allowed_warning":
            status = "warning"
        else:
            return
        if self.bridge.limit_once((kind, status, info.resets_at)):
            self._event({"kind": "limit", "status": status, "type": kind, "resets_at": info.resets_at,
                         "used": info.utilization})

    def _api_error(self, code: str, text: str) -> None:
        if code != "rate_limit":
            if code == "authentication_failed":
                # процесс стартовал с протухшим входом и не подгрузил коннекторы claude.ai —
                # гасим после хода, чтобы следующий ход поднял свежий процесс с новым входом
                self.close_after_turn = True
            self._event({"kind": "error", "code": code, "text": text[:2000]})
            return
        known = self.bridge.limit_rejected()
        resets = (known or {}).get("resets_at") or resets_from_text(text)
        kind = (known or {}).get("type") or ("seven_day" if "weekly" in text.lower() else "five_hour")
        self.limit_reset = resets
        self._event({"kind": "limit", "status": "rejected", "type": kind, "resets_at": resets, "text": text[:600]})
        if self.auto_resume:                # автопродолжение снова упёрлось в лимит — ждём следующего окна
            self.schedule_resume()

    def _last_limit_reset(self) -> float | None:
        """Если мост перезапускался после события limit — берём resets_at из последней записи ленты."""
        rows = self.bridge.db.execute(
            "SELECT data, ts FROM events WHERE session = ? AND data LIKE '%\"limit\"%' ORDER BY id DESC LIMIT 10",
            (self.id,),
        ).fetchall()
        for row in rows:
            try:
                data = json.loads(row["data"] or "{}")
            except ValueError:
                continue
            if data.get("kind") != "limit" or data.get("status") != "rejected":
                continue
            return data.get("resets_at") or resets_from_text(str(data.get("text") or ""), row["ts"])
        return None

    def schedule_resume(self, at: float | None = None) -> None:
        """«Продолжить, когда восстановится»: время — из лимита (+ минута), иначе — попытка через полчаса."""
        now = time.time()
        reset = self.limit_reset or self._last_limit_reset()
        if reset and not self.limit_reset:
            self.limit_reset = reset
        at = at or ((reset + RESUME_GAP) if reset and reset > now else now + RETRY_SEC)
        self.bridge.update(self.id, resume_at=max(at, now + 5))

    def cancel_resume(self) -> None:
        self.auto_resume = False
        if self.row.get("resume_at"):
            self.bridge.update(self.id, resume_at=None)

    async def resume(self, auto: bool = False) -> None:
        """Продолжить после лимита или ошибки: отложенные сообщения — вместе с «продолжай»."""
        if self.row.get("resume_at"):
            self.bridge.update(self.id, resume_at=None)
        if self.status != "idle":
            return
        self.auto_resume = auto
        lead = RESUME if (self.limit_reset or auto) else RETRY
        await self._flush([q for q in self.outbox if not q.get("hold")], lead=lead)

    async def _sync_branch(self) -> None:
        """Если агент переключил ветку (git checkout / git switch) — обновляем ветку сессии и шапку."""
        if self.row.get("project") == "server" or not self.row.get("cwd"):
            return
        try:
            br = await asyncio.to_thread(projects.current_branch, self.row["cwd"])
        except Exception:  # noqa: BLE001
            return
        if br and br != self.row.get("branch"):
            self.bridge.update(self.id, branch=br)

    async def _after_turn(self) -> None:
        """Ход закончился: синхронизируем ветку; без ошибки и «Стоп» — отложенные сообщения уходят одним следующим сообщением."""
        await self._sync_branch()
        failed, self.turn_failed = self.turn_failed, False
        close, self.close_after_turn = self.close_after_turn, False
        restart, self.restart_after_turn = self.restart_after_turn, False
        if close and self.client and self.status == "idle" and not self.pending:
            log.info("[%s] auth error — closing process so next turn reloads sign-in and connectors", self.id)
            await self.close()
        elif restart and self.client and self.status == "idle" and not self.pending:
            await self.close()              # модель на другом сервере — следующий ход поднимет процесс с её окружением
        if failed or self.stopped:
            return
        self.auto_resume = False
        self.limit_reset = None
        if self.row.get("recover_count"):
            self.bridge.update(self.id, recover_count=0)
        ready = [q for q in self.outbox if not q.get("hold")]
        if ready and self.status == "idle":
            await self._flush(ready)

    async def _context(self) -> None:
        client = self.client
        if not client:
            return
        try:
            usage = await asyncio.wait_for(client.get_context_usage(), 20)
        except Exception as e:  # noqa: BLE001
            log.info("[%s] context usage: %s", self.id, e)
            return
        percent = round(float(usage.get("percentage") or 0), 1)
        self.bridge.update(self.id, context=percent, ctx_tokens=int(usage.get("totalTokens") or 0) or None)
        self._live({"kind": "context", "percent": percent, "total": usage.get("totalTokens"),
                    "max": usage.get("maxTokens")})

    # ── вопросы и ключи: ход ждёт владельца ─────────────────────────────────

    async def _wait(self, rid: str, kind: str):
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = (kind, fut)
        self._set_status("waiting")
        self._live({"kind": "session", "session": self.public()})
        try:
            return await fut
        finally:
            had = self.pending.pop(rid, None) is not None
            if had or self.status == "waiting":
                self._set_status("running" if self.client else "idle")
                self._live({"kind": "session", "session": self.public()})

    # Ключ через MCP Yune (request_secret): вызов агента короткий (клиенты MCP рвут его на минуте), карточка живёт дольше —
    # повторный вызов с тем же именем и файлом ждёт её же. Агент закончил ход — сохранённый ключ будит сессию.

    async def ask_secret(self, name: str, purpose: str, path: str, wait: float) -> dict:
        name = name.strip()
        if not envfile.NAME_RE.match(name):
            raise BridgeError("name — uppercase latin letters, digits and _")
        owns = extension.attr("owns_secret")
        full = os.path.join(self.row["cwd"], os.path.expanduser(path.strip() or ".env"))
        try:
            full = full if owns and owns(full) else await asyncio.to_thread(envfile.resolve, self.row["cwd"], path)
        except envfile.SecretError as e:
            raise BridgeError(str(e)) from None
        key = (name, full)
        ask = self.asks.get(key)
        if not ask:
            ask = self.asks[key] = {"rid": uuid.uuid4().hex[:12], "waiters": 0}
            ask["task"] = asyncio.create_task(self._secret_flow(ask, key, purpose))
        ask["waiters"] += 1
        try:
            result = await asyncio.wait_for(asyncio.shield(ask["task"]), wait)
        except asyncio.TimeoutError:
            return {"state": "waiting", "path": full}
        finally:
            ask["waiters"] -= 1
        if self.asks.get(key) is ask:
            del self.asks[key]
        return result

    async def _secret_flow(self, ask: dict, key: tuple[str, str], purpose: str) -> dict:
        (name, path), rid = key, ask["rid"]
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = ("secret", fut)
        self._event({"kind": "secret", "rid": rid, "name": name, "path": path, "purpose": purpose, "file": True})
        if self.status == "running":
            self._set_status("waiting")
        self._live({"kind": "session", "session": self.public()})
        try:
            value = await fut
        finally:
            had = self.pending.pop(rid, None) is not None
            if had or self.status == "waiting":
                if self.status == "waiting":        # ход мог уже кончиться (idle) — тогда не трогаем
                    self._set_status("running")
                self._live({"kind": "session", "session": self.public()})
        if value is None:
            result = {"state": "declined", "path": path}
        else:
            try:
                result = await self._secret_save(path, name, value)
            except (envfile.SecretError, OSError) as e:
                result = {"state": "failed", "path": path, "error": str(e)}
            except Exception:  # noqa: BLE001 — текст чужой ошибки не показываем: в нём может быть значение
                log.error("[%s] secret %s was not saved", self.id, name)
                result = {"state": "failed", "path": path, "error": "internal error"}
            value = None
        saved = result["state"] == "saved"
        self._event({"kind": "secret_done", "rid": rid, "ok": saved, "path": path, "declined": result["state"] == "declined",
                     "text": result.get("note") or result.get("error") or ""})
        if not ask["waiters"]:
            asyncio.create_task(self._secret_wake(ask, key, result))
        return result

    async def _secret_save(self, path: str, name: str, value: str) -> dict:
        own = extension.attr("save_secret")
        got = await own(path, name, value) if own else None
        if got is not None:
            return {"state": "saved", "path": path, "replaced": bool(got.get("replaced")), "note": got.get("note") or ""}
        replaced = await asyncio.to_thread(envfile.save, path, name, value)
        bare = await asyncio.to_thread(envfile.unignored, path)
        return {"state": "saved", "path": path, "replaced": replaced,
                "note": "The file is not in .gitignore — add it." if bare else ""}

    async def _secret_wake(self, ask: dict, key: tuple[str, str], result: dict) -> None:
        """Ответили, когда агент вызова не держал: спросит снова — получит итог; закончил ход — будим сессию."""
        for _ in range(SECRET_WAKE_SEC // 2):
            await asyncio.sleep(2)
            if self.asks.get(key) is not ask:
                return                          # агент сам спросил ещё раз
            if self.status == "idle":
                break
        if self.asks.get(key) is ask:
            del self.asks[key]
        if result["state"] != "saved" or self.stopped or self.status != "idle":
            return
        await self._flush([q for q in self.outbox if not q.get("hold")],
                          lead=f"[The owner entered {key[0]}: saved to {key[1]}. {result.get('note') or ''} Continue.]")

    # Платёжная заявка через MCP (request_payment): карточка в ленте сессии, ожидание до wait сек, при решении позже — будим
    # сессию. Состояние заявки — только в базе сайта: «Стоп», закрытие процесса и перезапуск моста её не решают, карточка
    # живёт до ответа владельца или срока ttl. Разрешение платить выдаёт тоже только сайт, один раз (claim_approval).

    async def ask_payment(self, payment: dict, wait: float, ttl: float | None = None) -> dict:
        rid = str(payment.get("id") or "")
        if not rid:
            raise BridgeError("payment id is required")
        ask = self.pay_asks.get(rid)
        if not ask or "task" not in ask:
            ask = self.pay_asks[rid] = {"rid": rid, "waiters": 0, "released": asyncio.Event()}
            ask["task"] = asyncio.create_task(self._payment_flow(ask, payment, ttl))
        ask["waiters"] += 1
        released = asyncio.create_task(ask["released"].wait())
        try:
            await asyncio.wait({ask["task"], released}, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
        finally:
            released.cancel()
            ask["waiters"] -= 1
        if not ask["task"].done():
            return {"state": "waiting", "rid": rid}
        if self.pay_asks.get(rid) is ask:
            del self.pay_asks[rid]
        return ask["task"].result()

    async def _payment_flow(self, ask: dict, payment: dict, ttl: float | None) -> dict:
        rid = ask["rid"]
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = ("payment", fut)
        self._event({"kind": "payment", "rid": rid, "payment": payment})
        if self.status == "running":
            self._set_status("waiting")
        self._live({"kind": "session", "session": self.public()})
        try:
            result = await asyncio.wait_for(fut, ttl)
        except asyncio.TimeoutError:
            result = {**payment, "status": "expired"}
        finally:
            had = self.pending.pop(rid, None) is not None
            if had or self.status == "waiting":
                if self.status == "waiting":
                    self._set_status("running")
                self._live({"kind": "session", "session": self.public()})
        if not isinstance(result, dict):        # сессию удалили: решения не было, итог не выдумываем
            if self.pay_asks.get(rid) is ask:
                del self.pay_asks[rid]
            return {"state": "waiting", "rid": rid}
        self._event({"kind": "payment_done", "rid": rid, "payment": result})
        if not ask["waiters"]:
            asyncio.create_task(self._payment_wake(ask, rid, result))
        return {"state": result.get("status") or "waiting", "payment": result}

    def notify_payment(self, rid: str, payment: dict) -> None:
        entry = self.pending.get(rid)
        if entry and entry[0] == "payment":
            self.resolve(rid, "payment", payment)
            return
        # Поздний отчёт (payment_report: sent/failed/uncertain) или решение, которого мост уже не ждал (перезапускался)
        self._event({"kind": "payment_done", "rid": rid, "payment": payment})
        if payment.get("status") in ("approved", "declined"):
            ask = self.pay_asks[rid] = {"rid": rid, "waiters": 0}
            asyncio.create_task(self._payment_wake(ask, rid, payment))

    def _payment_release(self) -> None:
        """«Стоп»: вызов агента оборван — никто его ответа не ждёт. Карточка остаётся, решение разбудит сессию."""
        for ask in self.pay_asks.values():
            if "released" in ask:
                ask["released"].set()
                ask["released"] = asyncio.Event()

    async def _payment_wake(self, ask: dict, rid: str, payment: dict) -> None:
        for _ in range(SECRET_WAKE_SEC // 2):
            if self.pay_asks.get(rid) is not ask:
                return
            if self.status == "idle":
                break
            await asyncio.sleep(2)
        if self.pay_asks.get(rid) is ask:
            del self.pay_asks[rid]
        st = payment.get("status")
        # «Стоп» до решения: отказ и так ничего не меняет, а «Подтвердить» — явная команда владельца продолжать
        if st not in ("approved", "declined") or self.status != "idle" or (self.stopped and st != "approved"):
            return
        if st == "approved":
            cur = payment.get("currency")
            lead = (
                f"[The owner APPROVED payment {rid}: {payment.get('debit_total')} {cur} (recipient gets "
                f"{payment.get('recipient_gets')} {cur}) to {payment.get('to')} via {payment.get('channel_slug')}. "
                f"Before paying, call request_payment once more with the same arguments and idempotency_key='{rid}': it hands "
                f"out the one-time permission. Pay only if it returns state=approved, then call payment_report.]"
            )
        else:
            note = payment.get("decline_reason") or ""
            lead = f"[The owner DECLINED payment {rid}." + (f" Reason: {note}" if note else "") + " Do not pay.]"
        await self._flush([q for q in self.outbox if not q.get("hold")], lead=lead)

    async def _pre_tool(self, data: dict, tool_use_id, ctx) -> dict:
        """Хук PreToolUse: решение по режиму доступа раньше allow-правил настроек и режима SDK. full и чтение — без
        мнения ({}); read — отказ сразу; ask — «спросить»: вызов уходит в can_use_tool, там ждём владельца."""
        name = str((data or {}).get("tool_name") or "")
        access = self.access
        rules = self.rules
        if rules and name != "AskUserQuestion":
            # права агента: нельзя — отказ сразу; спросить — карточка; можно — дальше решает режим доступа сессии
            verdict, why = self._rule(rules, name, (data or {}).get("tool_input") or {})
            if verdict == "deny":
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                               "permissionDecisionReason": why}}
            if verdict == "ask" or (access == "ask" and not reads(name)):
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}
            if access == "read" and not reads(name):
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                               "permissionDecisionReason": DENY_READ}}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}
        if access in ("full", "auto") or reads(name):
            return {}                           # auto — решает сам Claude Code; спросит — придёт в can_use_tool
        if access == "read":
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": DENY_READ}}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}

    def _rule(self, rules: dict, name: str, inp: dict) -> tuple[str, str]:
        """Решение по правам агента; отказ — заметкой в ленту (сайт собирает из них журнал прав агента)."""
        verdict, why = agent_rules.decide(rules, name, inp, self.row["cwd"], reads(name))
        if verdict == "deny":
            what = inp.get("command") or inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or name
            self._event({"kind": "note", "code": "rule_denied", "name": name, "what": str(what)[:200], "text": why})
        return verdict, why

    async def _can_use_tool(self, name: str, inp: dict, ctx):
        rules = self.rules
        if rules and name != "AskUserQuestion":
            verdict, why = agent_rules.decide(rules, name, inp, self.row["cwd"], reads(name))
            if verdict == "deny":
                return PermissionResultDeny(message=why)
            if verdict == "ask" or (self.access == "ask" and not reads(name)):
                return await self._permit(name, inp, ctx)
            if self.access == "read" and not reads(name):
                return PermissionResultDeny(message=DENY_READ)
            return PermissionResultAllow(updated_input=inp)
        if name != "AskUserQuestion":
            access = self.access
            if access == "full" or reads(name):
                return PermissionResultAllow(updated_input=inp)
            if access == "read":
                return PermissionResultDeny(message=DENY_READ)
            return await self._permit(name, inp, ctx)
        rid = ctx.tool_use_id or uuid.uuid4().hex[:12]
        self._event({"kind": "question", "rid": rid, "questions": _trim(inp.get("questions") or [])})
        answers = await self._wait(rid, "question")
        files = self._answer_files.pop(rid, [])
        if answers is None:
            return PermissionResultDeny(message="The owner stopped the turn", interrupt=True)
        answers = match_answers(inp.get("questions") or [], answers)
        self._event({"kind": "answer", "rid": rid, "answers": answers})
        if files:
            note = self._files_note(files)
            keys = list(answers.keys())
            if keys:
                answers[keys[-1]] = (str(answers[keys[-1]] or "").strip() + "\n\n" + note).strip()
            else:
                answers["Attached files"] = note
        return PermissionResultAllow(updated_input={**inp, "answers": answers})

    async def _permit(self, name: str, inp: dict, ctx):
        """«Спрашивать»: карточка на сайте (событие permission, пуш), ход ждёт ответа владельца. Запретил с текстом —
        агент получает текст вместо действия; «Разрешить всё в этой сессии» — режим full."""
        rid = getattr(ctx, "tool_use_id", None) or uuid.uuid4().hex[:12]
        self._event({"kind": "permission", "rid": rid, "name": name, "input": _trim(inp, 1500),
                     "agent_id": getattr(ctx, "agent_id", None)})
        answer = await self._wait(rid, "permission")
        if answer is None:
            return PermissionResultDeny(message="The owner stopped the turn", interrupt=True)
        decision, said = answer.get("decision"), answer.get("text") or None
        self._event({"kind": "permit", "rid": rid, "decision": decision, "text": said})
        if decision == "all":
            await self.set_access("full")
        if decision in ("allow", "all"):
            return PermissionResultAllow(updated_input=inp)
        if self.access == "read":                # пока ждали, владелец включил «Только чтение»
            return PermissionResultDeny(message=DENY_READ)
        return PermissionResultDeny(message=DENY_SAID.format(said) if said else DENY_ASK)

    async def set_access(self, access: str) -> None:
        """Режим доступа сессии. Claude Code — сразу (живому процессу set_permission_mode), Codex — со следующего хода.
        Ждущие разрешения решаются новым режимом: «Полный доступ» — разрешить, «Только чтение» — запретить."""
        if access not in ACCESS:
            raise BridgeError("no such mode")
        if access == self.access:
            return
        self.bridge.update(self.id, access=access)
        await self._apply_access()
        if access in ("full", "read"):
            verdict = {"decision": "allow" if access == "full" else "deny"}
            for rid, (kind, fut) in list(self.pending.items()):
                if kind == "permission" and not fut.done():
                    fut.set_result(verdict)
        self._event({"kind": "note", "access": access, "agent": self.row.get("agent") or "claude"})

    async def _apply_access(self) -> None:
        client = self.client
        if not client:
            return                          # следующий процесс поднимется с новым режимом (_options)
        try:
            await client.set_permission_mode(self._sdk_mode())
        except Exception as e:  # noqa: BLE001
            # CLI не смог сменить режим на ходу — хук и can_use_tool всё равно смотрят на новый режим,
            # а процесс перезапустим, когда ход закончится (чтобы режим CLI не расходился с базой)
            log.info("[%s] set_permission_mode: %s", self.id, e)
            if self.status == "idle":
                await self.close()
            else:
                self.restart_after_turn = True

    def _access_note(self) -> str:
        """Режим доступа — агенту в конце сообщения, когда поменялся (в ленту не попадает). Новая сессия в полном
        доступе — ничего; после рестарта моста про режим «Спрашивать» / «Только чтение» напоминаем снова."""
        access, told = self.access, self.access_told
        self.access_told = access
        if access == told or (told is None and access == "full"):
            return ""
        return "\n\n" + self.access_notes[access]

    def resolve(self, rid: str, kind: str, value) -> None:
        entry = self.pending.get(rid)
        if not entry or entry[0] != kind:
            raise BridgeError("this question is already closed")
        self.pending.pop(rid, None)
        if not self.pending and self.status == "waiting":
            self._set_status("running" if self.client else "idle")
        self._live({"kind": "session", "session": self.public()})
        if not entry[1].done():
            entry[1].set_result(value)

    def _resolve_fids(self, fids: list[str] | None) -> list[dict]:
        clean = [str(f) for f in (fids or [])[:20] if f]
        return [f for f in (self.bridge.file_info(self.id, fid) for fid in clean) if f]

    @staticmethod
    def _files_note(files: list[dict]) -> str:
        if not files:
            return ""
        return "Files attached by the owner:\n" + "\n".join(
            f"- {f['path']} ({f['name']}, {f['mime']})" for f in files
        )

    async def answer_question(self, rid: str, answers: dict[str, str], fids: list[str] | None = None,
                              answer: dict | None = None) -> bool:
        """Ответ на вопрос (AskUserQuestion / ask_question). Приложенные файлы вкладываются прямо в ответ агенту
        (True — дублирующий /send не нужен); если мост перезапускался, продолжаем сессию с ответами и файлами."""
        entry = self.pending.get(rid)
        if entry and entry[0] == "question":
            files = self._resolve_fids(fids)
            if files:
                self._answer_files[rid] = files
                self._event({"kind": "user", "text": "",
                             "files": [{k: f[k] for k in ("fid", "name", "mime", "size")} for f in files]})
            self.pending.pop(rid, None)
            if not self.pending and self.status == "waiting":
                self._set_status("running" if self.client else "idle")
            self._live({"kind": "session", "session": self.public()})
            if not entry[1].done():
                entry[1].set_result(answers)
            return bool(files)
        rows = self.bridge.db.execute(
            "SELECT id, data FROM events WHERE session = ? ORDER BY id DESC LIMIT 200", (self.id,)
        ).fetchall()
        q_ev = None
        for r in rows:
            ev = json.loads(r["data"] or "{}")
            if ev.get("rid") != rid:
                continue
            if ev.get("kind") == "answer":
                raise BridgeError("this question is already closed")
            if ev.get("kind") == "question":
                q_ev = ev
                break
        if not q_ev:
            raise BridgeError("this question is already closed")
        matched = match_answers(q_ev.get("questions") or [], answers)
        if isinstance(answer, dict) and "visual_boards" in answer:
            self.visual_boards = bool(answer["visual_boards"])
        self.last_active = time.monotonic()
        if self.row.get("snoozed"):
            self.bridge.update(self.id, snoozed=0)
        self._event({"kind": "answer", "rid": rid, "answers": matched})
        clean_fids = [str(f) for f in (fids or [])[:20] if f]
        files = [f for f in (self.bridge.file_info(self.id, fid) for fid in clean_fids) if f]
        images = [f["path"] for f in files if f["mime"].startswith("image/")]
        pairs = "\n".join(f"- {q} → {a}" for q, a in matched.items())
        prompt = f"Answering your previous question (the bridge restarted while waiting for the reply):\n{pairs}\n\nContinue with these answers in mind."
        if self.status != "idle":
            await self.send(prompt, clean_fids, answer, mode="auto")
            return True
        if files:
            self._event({"kind": "user", "text": "",
                         "files": [{k: f[k] for k in ("fid", "name", "mime", "size")} for f in files]})
            prompt += "\n\nFiles from the owner:\n" + "\n".join(
                f"- {f['path']} ({f['name']}, {f['mime']})" for f in files
            )
        self.stopped = False
        prompt = self._with_intro(prompt) + self._answer_note(answer) + self._access_note()
        self._live({"kind": "session", "session": self.public()})
        await self._submit(prompt, images)
        return True

    # ── действия владельца ──────────────────────────────────────────────────

    async def send(self, text: str, fids: list[str] | None = None, answer: dict | None = None,
                   mode: str = "auto") -> None:
        """Сообщение владельца. Агент работает — в очередь (mode later; now — сразу в идущий ход), свободен — сразу,
        вместе с тем, что ждало в очереди."""
        text = text.strip()
        files = [f for f in (self.bridge.file_info(self.id, fid) for fid in (fids or [])[:20]) if f]
        if not text and not files:
            raise BridgeError("empty message")
        if isinstance(answer, dict) and "visual_boards" in answer:
            self.visual_boards = bool(answer["visual_boards"])
        self.last_active = time.monotonic()
        if self.row.get("snoozed"):
            self.bridge.update(self.id, snoozed=0)          # написал в отложенную — снова в работе
        if self.row.get("recover_count"):
            self.bridge.update(self.id, recover_count=0)
        if not self.row["title"]:
            compact = " ".join(text.split())
            if len(compact) > 15:
                title = (compact[:15].rstrip(" ,.;:—-") or compact[:15]) + "…"
            else:
                title = compact or files[0]["name"]
            self.bridge.update(self.id, title=title)
        item = {"qid": uuid.uuid4().hex[:12], "ts": time.time(), "text": text, "files": [f["fid"] for f in files],
                "files_info": [{k: f[k] for k in ("fid", "name", "mime", "size")} for f in files], "answer": answer}
        if mode != "now" and (self.status != "idle" or mode == "later"):
            # Отложенные подряд — одно сообщение: второе почти всегда дополнение к первому (владелец, 14.11.2026).
            # Дописываем в последнее ждущее, если его сейчас не правят
            last = self.outbox[-1] if self.outbox and not self.outbox[-1].get("hold") else None
            if last:
                last["parts"] = (last.get("parts") or [last["text"]]) + [text]
                last["text"] = "\n\n".join(t for t in last["parts"] if t)
                last["files"] = (last.get("files") or []) + item["files"]
                last["files_info"] = (last.get("files_info") or []) + item["files_info"]
                last["answer"] = answer or last.get("answer")
                item = last
            else:
                self.outbox.append(item)
            self.bridge.outbox_put(self.id, item)
            self._live({"kind": "session", "session": self.public()})
            return
        ready = [q for q in self.outbox if not q.get("hold")] if self.status == "idle" else []
        await self._flush(ready + [item])

    async def queue_action(self, qid: str, op: str, text: str | None = None) -> None:
        """Отложенное сообщение: edit (новый текст), hold (владелец правит — не отправлять), cancel, now."""
        item = next((q for q in self.outbox if q["qid"] == qid), None)
        if not item:
            raise BridgeError("message already sent")
        if op == "edit":
            text = (text or "").strip()
            if not text and not item.get("files"):
                raise BridgeError("empty message")
            item.update(text=text, hold=False, parts=None)
            self.bridge.outbox_put(self.id, item)
        elif op == "hold":
            item["hold"] = True
            self.bridge.outbox_put(self.id, item)
        elif op == "cancel":
            self._unqueue([item])
        elif op == "now":
            if self.status != "idle" and not self.steer:
                await self.stop()               # Codex не берёт сообщение посреди хода — прерываем ход
                self.stopped = False
            await self._flush([item])
            return
        else:
            raise BridgeError("unknown op")
        self._live({"kind": "session", "session": self.public()})

    def _unqueue(self, items: list[dict]) -> None:
        gone = {q["qid"] for q in items}
        self.outbox = [q for q in self.outbox if q["qid"] not in gone]
        self.bridge.outbox_drop(self.id, gone)

    async def _flush(self, items: list[dict], lead: str = "", emit_resume: bool = True) -> None:
        """Сообщения — в ленту и агенту одним сообщением (несколько отложенных — одним, через пустую строку). lead — текст
        агенту перед ними («лимит восстановился — продолжай»); сообщений нет — в ленте «продолжай» (auto: resume)."""
        if self.status == "idle":
            self.turn_failed = self.stopped = self.close_after_turn = False
        self._unqueue([q for q in items if q["qid"] in {o["qid"] for o in self.outbox}])
        answer, images = None, []
        if lead and not items and emit_resume:
            self._event({"kind": "user", "text": "", "auto": "resume"})
        said = "\n\n".join(q["text"] for q in items if q["text"])
        files = [f for q in items for f in (self.bridge.file_info(self.id, fid) for fid in q.get("files") or []) if f]
        for q in items:
            answer = q.get("answer") or answer
        if isinstance(answer, dict) and "visual_boards" in answer:
            self.visual_boards = bool(answer["visual_boards"])
        if items:
            # режим ответа хода — в событии: сайт рисует ответ плеером, только если ход шёл в «Видео», а не по
            # нынешнему выбору под полем (иначе смена режима перекрашивала прежние ответы)
            self._event({"kind": "user", "text": said,
                         "files": [{k: f[k] for k in ("fid", "name", "mime", "size")} for f in files] or None,
                         **({"mode": str(answer.get("mode") or "text")} if answer else {})})
        text = said
        if files:
            text = (text or "Look at the files.") + "\n\nFiles from the owner:\n" + "\n".join(
                f"- {f['path']} ({f['name']}, {f['mime']})" for f in files)
            images = [f["path"] for f in files if f["mime"].startswith("image/")]
        text = "\n\n".join(p for p in [lead, self._shell_note(), text] if p)
        text = self._with_intro(text) + self._answer_note(answer) + self._access_note()
        self._live({"kind": "session", "session": self.public()})
        await self._submit(text, images)

    async def _submit(self, text: str, images: list[str]) -> None:
        # Сайт получает ответ сразу (сообщение уже в ленте, «Работает»), а процесс claude поднимается фоном:
        # запуск с resume — секунды, и всё это время поле ввода висело с неотправленным текстом
        self._set_status("running")
        asyncio.create_task(self._deliver(text))

    answer_mode: str | None = None       # режим ответа, о котором агент уже знает в этом процессе моста
    visual_boards: bool = True           # подсказка про визуальные доски выбора (настройка в профиле пользователя)

    def _answer_note(self, answer: dict | None) -> str:
        """Режим ответа на сайте («Текстом» / «Аудио» / «Видео») — агенту в конце сообщения, в ленту не попадает.
        Полные правила — при первом ходе и смене режима, дальше короткое напоминание. После рестарта моста про
        возобновлённую сессию не знаем, что агент уже слышал, — правила ещё раз (текстовый режим — короткой строкой)."""
        if not answer:
            return ""
        mode, last = str(answer.get("mode") or "text"), self.answer_mode
        self.answer_mode = mode
        if mode == last:
            note = str(answer.get("short") or "")
        elif mode == "text" and last is None and not self.row.get("claude_id"):
            note = ""                               # новая сессия в обычном режиме — говорить не о чем
        else:
            note = str(answer.get("rules") or "")
        return "\n\n" + note[:20000] if note else ""

    def _with_intro(self, text: str) -> str:
        """Первое сообщение сессии-продолжения: выжимка прежней сессии перед ним (один раз)."""
        intro = self.row.get("intro")
        if not intro:
            return text
        self.bridge.update(self.id, intro=None)
        return intro + text

    async def _deliver(self, text: str) -> None:
        try:
            await self._ensure()
            await self.client.query(text)
        except Exception as e:  # noqa: BLE001
            log.exception("[%s] deliver", self.id)
            self._event({"kind": "error", "code": "start", "text": str(e)[:500]})
            self._set_status("idle")

    async def compact(self) -> None:
        """«Сжать контекст» с сайта (кэш остыл или вот-вот остынет): /compact Claude Code — без пометок режима ответа и
        доступа, они стали бы указаниями для выжимки."""
        if (self.row.get("agent") or "claude") != "claude" or self.status != "idle":
            raise BridgeError("compact: Claude Code, idle only")     # сайт кнопку иначе не показывает
        self.turn_failed = self.stopped = self.close_after_turn = False
        await self._submit("/compact", [])          # конец — событие compact_boundary («Контекст сжат») и итог хода

    async def ultrareview(self, args: str, confirm: bool) -> dict:
        """Облачная проверка «/code-review ultra» — запросом хоста SDK ultrareview_launch (как у VS Code), а не текстом:
        слэш-команде в сессии без окна Claude Code оплату не подтверждает. confirm=False — только превью от Claude Code
        (что проверит, примерная цена; ничего не запускает и не списывает) — ответ сразу. confirm=True — запуск с
        согласием на оплату из usage credits аккаунта Claude: сборка и загрузка ветки бывают долгими, поэтому фоном —
        итог событием в ленте, ошибка — текстом и итогом хода с ошибкой (их ждёт поручение). Находки Claude Code
        пришлёт в сессию сам (task-notification) — процесс держим до них (sweep, REVIEW_MAX_SEC)."""
        if (self.row.get("agent") or "claude") != "claude":
            raise BridgeError("ultrareview: Claude Code sessions only")
        if self.status != "idle" or self.pending:
            raise BridgeError("ultrareview: the session is busy")
        if self.review and self.review["until"] > time.time():
            raise BridgeError("ultrareview: a review is already running in this session")
        args = " ".join(str(args or "").split())[:500]
        await self._ensure()
        request = {"subtype": "ultrareview_launch", "args": args, "confirm": bool(confirm)}
        if not confirm:
            res = await self._control(request, 50)
            return {"status": res.get("status") or "error",
                    **{k: res[k] for k in ("body", "message", "billingNote", "actionUrl") if res.get(k)}}
        self.last_active = time.monotonic()
        self.review = {"task": None, "until": time.time() + REVIEW_MAX_SEC, "url": None}
        self._event({"kind": "user", "text": "/code-review ultra" + (f" {args}" if args else "")})
        asyncio.create_task(self._ultrareview_launch(request))
        return {"status": "starting"}

    async def _control(self, request: dict, timeout: float) -> dict:
        query = getattr(self.client, "_query", None)
        if query is None or not hasattr(query, "_send_control_request"):
            raise BridgeError("ultrareview: this Claude Agent SDK can't send host requests — update the bridge")
        try:
            res = await query._send_control_request(request, timeout=timeout)
        except Exception as e:  # noqa: BLE001 — старый Claude Code отвечает «unknown subtype»: обновить claude
            raise BridgeError(f"ultrareview: {e}") from None
        return res if isinstance(res, dict) else {}

    async def _ultrareview_launch(self, request: dict) -> None:
        try:
            res = await self._control(request, 900)
            error = "" if res.get("status") == "launched" else (
                f"{res.get('message') or res.get('body') or res.get('status') or 'no answer'}"
                + (f" → {res['actionUrl']}" if res.get("actionUrl") else ""))
        except BridgeError as e:
            res, error = {}, str(e)
        if error:
            log.warning("[%s] ultrareview did not start: %s", self.id, error[:300])
            self.review = None
            self._event({"kind": "text", "text": f"Ultrareview did not start: {error[:3000]}"})
            self._event({"kind": "result", "cost": 0, "ms": 0, "turns": 0, "error": True, "errors": [error[:300]]})
        else:
            log.info("[%s] ultrareview launched: task %s", self.id, res.get("taskId"))
            self.review = {"task": res.get("taskId"), "until": time.time() + REVIEW_MAX_SEC, "url": res.get("sessionUrl")}
            self._event({"kind": "note", "code": "ultrareview", "text": str(res.get("message") or "Ultrareview launched")[:3000],
                         "url": res.get("sessionUrl")})
        self.last_active = time.monotonic()
        self._live({"kind": "session", "session": self.public()})

    async def rewind(self, event_id: int, text: str = "", fids: list[str] | None = None,
                     answers: dict | None = None, answer: dict | None = None) -> dict:
        """Откат текущей сессии Claude Code до выбранного сообщения пользователя или вопроса (AskUserQuestion):
        хвост событий после точки удаляется, транскрипт Claude форкается в новый claude_id, и ход сразу запускается
        с новым текстом или новым ответом на вопрос."""
        if (self.row.get("agent") or "claude") != "claude":
            raise BridgeError("rewind is only supported for Claude Code")
        row = self.bridge.db.execute(
            "SELECT id, data FROM events WHERE session = ? AND id = ?", (self.id, int(event_id))
        ).fetchone()
        if not row:
            raise BridgeError("event not found")
        target = json.loads(row["data"] or "{}")
        kind = target.get("kind")
        if kind not in ("user", "question"):
            raise BridgeError("can only rewind to a message or question")

        clean_fids = [str(f) for f in (fids or [])[:20] if f]
        if kind == "user":
            text = (text or "").strip()
            files = [f for f in (self.bridge.file_info(self.id, fid) for fid in clean_fids) if f]
            if not text and not files:
                raise BridgeError("empty message")
            prior_rows = self.bridge.db.execute(
                "SELECT id, data FROM events WHERE session = ? AND id < ? ORDER BY id",
                (self.id, int(event_id)),
            ).fetchall()
            user_index = 0
            for r in prior_rows:
                ev = json.loads(r["data"] or "{}")
                if ev.get("kind") == "user" and not ev.get("parent"):
                    user_index += 1
            after_id = int(prior_rows[-1]["id"]) if prior_rows else 0
            old_claude_id = self.row.get("claude_id")
            if user_index == 0 or not old_claude_id:
                new_claude_id = None
            else:
                try:
                    new_claude_id = await asyncio.to_thread(
                        rewind.fork_before_user, old_claude_id, user_index,
                        str(target.get("text") or ""), target.get("uuid"), self.row.get("title"),
                    )
                except (FileNotFoundError, ValueError) as e:
                    raise BridgeError(str(e)) from None
        else:
            if not isinstance(answers, dict) or not answers:
                raise BridgeError("answers must be an object")
            rid = str(target.get("rid") or "")
            old_claude_id = self.row.get("claude_id")
            if not rid or not old_claude_id:
                raise BridgeError("session history not found")
            matched = match_answers(target.get("questions") or [], answers)
            try:
                new_claude_id, qmode = await asyncio.to_thread(
                    rewind.fork_for_question, old_claude_id, rid, matched, self.row.get("title"),
                )
            except (FileNotFoundError, ValueError) as e:
                raise BridgeError(str(e)) from None
            after_id = int(event_id)

        self.stopped = True
        self.cancel_resume()
        if self.outbox:
            self._unqueue(list(self.outbox))
        self.shell_ctx.clear()
        self.live = ""
        await self.close()

        row_max = self.bridge.db.execute(
            "SELECT MAX(id) AS n FROM events WHERE session = ?", (self.id,)
        ).fetchone()
        upto_id = int(row_max["n"] or 0) if row_max else 0
        self.bridge.db.execute("DELETE FROM events WHERE session = ? AND id > ?", (self.id, after_id))
        self.bridge.update(
            self.id, claude_id=new_claude_id, cache_at=None, cache_ttl=None,
            context=None, ctx_tokens=None, resume_at=None,
        )
        self.answer_mode = None
        self.access_told = None
        self.compacted = False
        self.turn_failed = False
        self.stopped = False
        self.close_after_turn = False
        self.bridge.publish({"session": self.id, "kind": "rewound", "after_id": after_id, "upto_id": upto_id})
        self._live({"kind": "session", "session": self.public()})

        if kind == "user":
            await self.send(text, clean_fids, answer, mode="auto")
        else:
            self._event({"kind": "answer", "rid": rid, "answers": matched})
            files = [f for f in (self.bridge.file_info(self.id, fid) for fid in clean_fids) if f]
            images = [f["path"] for f in files if f["mime"].startswith("image/")]
            if qmode == "answered":
                prompt = "Continue using my updated answer to your question above."
            else:
                pairs = "\n".join(f"- {q} → {a}" for q, a in matched.items())
                prompt = f"Answering your previous question:\n{pairs}\n\nContinue with these answers in mind."
            if files:
                prompt += "\n\nFiles from the owner:\n" + "\n".join(
                    f"- {f['path']} ({f['name']}, {f['mime']})" for f in files
                )
            prompt = self._with_intro(prompt) + self._answer_note(answer) + self._access_note()
            self._live({"kind": "session", "session": self.public()})
            await self._submit(prompt, images)
        return {"after_id": after_id, "upto_id": upto_id, "session": self.public()}

    # ── «!» в поле сайта: команда владельца в терминале машины (как «!» в Claude Code; владелец 26.11.2026) ──────────
    # Выполняет мост, не агент: в папке сессии, от пользователя моста, оболочкой входа (zsh/bash; Windows — PowerShell),
    # без ввода с клавиатуры. В ленту — событие shell (команда), по ходу — живые куски вывода shell_out, в конце — shell_end
    # с выводом и кодом выхода. Итог агент получит со следующим сообщением владельца (_shell_note) — отдельного хода нет.
    # Режим доступа не ограничивает: он про агента, а это рука владельца
    SHELL_TIMEOUT = 600                     # сек: дольше — останавливаем
    SHELL_KEEP = 60000                      # знаков вывода в ленте (длиннее — начало и конец)
    SHELL_AGENT = 30000                     # знаков вывода агенту

    async def shell(self, cmd: str) -> str:
        cmd = cmd.strip()
        if not cmd:
            raise BridgeError("empty command")
        if len(self.shells) >= 3:
            raise BridgeError("three commands are already running in this session")
        shid = uuid.uuid4().hex[:10]
        self.last_active = time.monotonic()
        if self.row.get("snoozed"):
            self.bridge.update(self.id, snoozed=0)
        if not self.row["title"]:
            self.bridge.update(self.id, title=("! " + " ".join(cmd.split()))[:70])
        self._event({"kind": "shell", "shid": shid, "cmd": cmd[:8000]})
        self.shells[shid] = {"proc": None, "stopped": False}
        asyncio.create_task(self._shell_run(shid, cmd))
        return shid

    @staticmethod
    def _shell_argv(cmd: str) -> list[str]:
        if os.name == "nt":                 # вывод PowerShell — в UTF-8 (японская Windows иначе отдаёт cp932)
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

    async def _shell_run(self, shid: str, cmd: str) -> None:
        out: list[str] = []
        size, t0, code, timeout = 0, time.monotonic(), None, False
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            await self.ensure_cwd()
            proc = await asyncio.create_subprocess_exec(
                *self._shell_argv(cmd), cwd=self.row["cwd"], stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=os.name != "nt")
            self.shells[shid]["proc"] = proc

            async def pump() -> None:
                nonlocal size
                while True:
                    chunk = await proc.stdout.read(8192)
                    if not chunk:
                        break
                    text = dec.decode(chunk)
                    out.append(text)
                    size += len(text)
                    if size <= self.SHELL_KEEP and text:
                        self._live({"kind": "shell_out", "shid": shid, "text": text})
            try:
                await asyncio.wait_for(pump(), timeout=self.SHELL_TIMEOUT)
            except asyncio.TimeoutError:
                timeout = True
                self._shell_kill(proc)
            code = await proc.wait()
        except Exception as e:  # noqa: BLE001
            out.append(f"\n{type(e).__name__}: {e}")
            code = -1
        tail = dec.decode(b"", final=True)
        if tail:
            out.append(tail)
        full = "".join(out)
        keep = full if len(full) <= self.SHELL_KEEP else full[:10000] + "\n…\n" + full[-(self.SHELL_KEEP - 10000):]
        stopped = self.shells.get(shid, {}).get("stopped", False)
        self.shells.pop(shid, None)
        self._event({"kind": "shell_end", "shid": shid, "code": code, "out": keep, "secs": round(time.monotonic() - t0, 1),
                     "stopped": stopped or None, "timeout": timeout or None})
        agent_out = full if len(full) <= self.SHELL_AGENT else "…\n" + full[-self.SHELL_AGENT:]
        self.shell_ctx.append({"cmd": cmd, "out": agent_out, "code": code, "stopped": stopped or timeout})

    @staticmethod
    def _shell_kill(proc) -> None:
        try:
            if os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    async def shell_stop(self, shid: str) -> None:
        sh = self.shells.get(shid)
        if not sh or not sh.get("proc"):
            raise BridgeError("no such command running")
        sh["stopped"] = True
        proc = sh["proc"]
        self._shell_kill(proc)
        try:                                # не ушла за 3 с — добить
            await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=3)
        except asyncio.TimeoutError:
            try:
                if os.name == "nt":
                    proc.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    def _shell_note(self) -> str:
        """Команды владельца с прошлого сообщения — агенту, как «!» в Claude Code (bash-input / bash-stdout)."""
        if not self.shell_ctx:
            return ""
        parts = ["The owner ran these commands in the session's terminal themselves (output for your context):"]
        for c in self.shell_ctx:
            note = " (stopped)" if c["stopped"] else f" (exit code {c['code']})" if c["code"] else ""
            parts.append(f"<bash-input>{c['cmd']}</bash-input>{note}\n<bash-stdout>{c['out'].rstrip()}</bash-stdout>")
        self.shell_ctx = []
        return "\n".join(parts)

    # ── живой PTY-терминал шторки Workspace (отдельно от ленты чата, со стримингом и Ctrl+C) ────────────────

    _TERM_MAX_BUF = 65536
    _TERM_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x07")

    def _term_clean(self, raw: str) -> str:
        s = self._TERM_ANSI.sub("", raw).replace("\r\n", "\n")
        if "\r" in s:
            s = "\n".join(part.rsplit("\r", 1)[-1] for part in s.split("\n"))
        return s

    def term_state(self, clear: bool = False) -> dict:
        t = self._term
        if clear and t is not None:
            t["buf"] = ""
        alive = bool(t and t.get("alive"))
        return {"ok": True, "alive": alive, "output": (t or {}).get("buf") or "",
                "code": (t or {}).get("code"), "cwd": self.row["cwd"]}

    async def term_start(self, cmd: str | None = None) -> dict:
        t = self._term
        if t and t.get("alive"):
            if cmd and cmd.strip():
                await self.term_input(cmd.strip() + "\n")
            return self.term_state()
        await self.ensure_cwd()
        cwd = self.row["cwd"]
        if not os.path.isdir(cwd):
            raise BridgeError("session folder does not exist")
        t = {"proc": None, "master": None, "task": None, "buf": (t or {}).get("buf") or "", "alive": True, "code": None}
        self._term = t
        env = {**os.environ, "TERM": "xterm-256color", "COLUMNS": "100", "LINES": "30"}
        if os.name != "nt":
            import pty
            master, slave = pty.openpty()
            try:
                import fcntl
                import struct
                import termios
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
            except Exception:  # noqa: BLE001
                pass
            sh = os.environ.get("SHELL") or "/bin/bash"
            if not os.path.exists(sh):
                sh = "/bin/sh"
            argv = [sh, "-i"]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            except Exception:
                os.close(master)
                os.close(slave)
                t["alive"] = False
                raise
            os.close(slave)
            t["proc"] = proc
            t["master"] = master
            t["task"] = asyncio.create_task(self._term_pump_pty(t))
        else:
            proc = await asyncio.create_subprocess_exec(
                "powershell.exe", "-NoLogo", "-NoProfile", "-Command", "-",
                cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            t["proc"] = proc
            t["task"] = asyncio.create_task(self._term_pump_pipe(t))
        self._live({"kind": "ws_term", "op": "start"})
        if cmd and cmd.strip():
            await asyncio.sleep(0.08)
            await self.term_input(cmd.strip() + "\n")
        return self.term_state()

    def _term_append(self, t: dict, text: str) -> None:
        if not text:
            return
        t["buf"] = (t.get("buf") or "") + text
        if len(t["buf"]) > self._TERM_MAX_BUF:
            t["buf"] = t["buf"][-self._TERM_MAX_BUF:]
        self._live({"kind": "ws_term", "op": "out", "text": text})

    async def _term_pump_pty(self, t: dict) -> None:
        master = t["master"]
        proc = t["proc"]
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                try:
                    chunk = await asyncio.to_thread(os.read, master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                self._term_append(t, self._term_clean(dec.decode(chunk)))
            tail = dec.decode(b"", final=True)
            if tail:
                self._term_append(t, self._term_clean(tail))
        finally:
            try:
                os.close(master)
            except OSError:
                pass
            t["master"] = None
            code = await proc.wait()
            t["alive"] = False
            t["code"] = code
            self._live({"kind": "ws_term", "op": "exit", "code": code})

    async def _term_pump_pipe(self, t: dict) -> None:
        proc = t["proc"]
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while proc.stdout:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                self._term_append(t, self._term_clean(dec.decode(chunk)))
            tail = dec.decode(b"", final=True)
            if tail:
                self._term_append(t, self._term_clean(tail))
        finally:
            code = await proc.wait()
            t["alive"] = False
            t["code"] = code
            self._live({"kind": "ws_term", "op": "exit", "code": code})

    async def term_input(self, data: str = "", ctrl: str = "") -> dict:
        t = self._term
        if not t or not t.get("alive"):
            if ctrl:
                return self.term_state()
            await self.term_start(data)
            return self.term_state()
        ctrl = (ctrl or "").strip().lower()
        if ctrl == "c":
            payload = b"\x03"
        elif ctrl == "d":
            payload = b"\x04"
        else:
            payload = str(data or "").encode("utf-8")
        if t.get("master") is not None:
            try:
                await asyncio.to_thread(os.write, t["master"], payload)
            except OSError:
                pass
        elif t.get("proc") and t["proc"].stdin:
            if ctrl == "c":
                self._shell_kill(t["proc"])
            else:
                t["proc"].stdin.write(payload)
                await t["proc"].stdin.drain()
        return self.term_state()

    async def term_kill(self) -> dict:
        t = self._term
        if not t:
            return self.term_state()
        proc = t.get("proc")
        if proc and proc.returncode is None:
            self._shell_kill(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                try:
                    if os.name == "nt":
                        proc.kill()
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
        t["alive"] = False
        return self.term_state()

    async def stop(self) -> None:
        self.stopped = True
        self.cancel_resume()
        for kind, fut in list(self.pending.values()):
            if kind != "payment" and not fut.done():
                fut.set_result(None)
        self._payment_release()
        if self.client and self.status != "idle":
            try:
                await self.client.interrupt()
            except Exception as e:  # noqa: BLE001
                log.info("[%s] interrupt: %s", self.id, e)
            self._event({"kind": "note", "code": "stopped", "text": "Stopped"})

    async def configure(self, model: str | None, effort: str | None) -> None:
        """Модель и уровень — из списка Claude Code (agents.models). Уровня, которого у новой модели нет, не передаём."""
        changes = {}
        old_model = self.row["model"]
        if model and model != self.row["model"]:
            if not agents.valid_model("claude", model):
                raise BridgeError("no such model")
            changes["model"] = model
        target = changes.get("model", self.row["model"])
        if effort and effort != self.row["effort"]:
            if not agents.valid_effort("claude", target, effort):
                raise BridgeError("no such level")
            changes["effort"] = effort
        elif self.row["effort"] and "model" in changes and not agents.valid_effort("claude", target, self.row["effort"]):
            changes["effort"] = ""
        if not changes:
            return
        moved = "model" in changes and local_models.provider(target) != local_models.provider(old_model)
        self.bridge.update(self.id, **changes)
        if self.client:
            if ("effort" in changes or moved) and self.status == "idle":
                await self.close()          # effort и сервер модели — параметры запуска: следующий ход поднимет новый процесс
            elif moved:
                self.restart_after_turn = True      # посреди хода процесс не трогаем — новый с конца хода
            elif "model" in changes:
                await self.client.set_model(_model_arg(target))
        name = next((m["name"] for m in agents.models("claude") if m["id"] == self.row["model"]), self.row["model"])
        what = ", ".join(x for x in (name, self.row["effort"]) if x)
        self._event({"kind": "note", "code": "next", "what": what, "text": "Next: " + what})


class Bridge:
    def __init__(self, data_dir: str = DATA):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, "bridge.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(sessions)")}
        for name, ddl in COLUMNS.items():
            if name not in have:
                self.db.execute(f"ALTER TABLE sessions ADD COLUMN {name} {ddl}")
        self.sessions: dict[str, Session] = {}
        self.subscribers: set[asyncio.Queue] = set()
        self.limits: dict[str, dict] = {}           # лимиты подписки Claude по окнам: последнее от Claude Code
        self.limit_seen: set[tuple] = set()         # предупреждения, уже показанные в ленте
        self.auto_compacted: dict[str, float] = {}  # сессия → cache_at, по которому автосжатие уже было (не повторять)
        self._last_wt_gc: float = 0.0               # последний прогон сборщика неиспользуемых worktree (monotonic)
        self.wt_lock = asyncio.Lock()               # уборка worktree и его возврат — по очереди
        self.shutting_down: bool = False            # True во время shutdown(): active_turn в БД не обнуляется

    # ── база ────────────────────────────────────────────────────────────────

    def _row(self, sid: str) -> dict | None:
        row = self.db.execute("SELECT * FROM sessions WHERE id = ? AND archived = 0", (sid,)).fetchone()
        return dict(row) if row else None

    def get(self, sid: str) -> Session:
        if sid not in self.sessions:
            row = self._row(sid)
            if not row:
                raise BridgeError("no such session")
            self.sessions[sid] = _session_class(row)(self, row)
        return self.sessions[sid]

    def update(self, sid: str, **fields) -> None:
        fields["updated"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*fields.values(), sid))
        if sid in self.sessions:
            self.sessions[sid].row.update(fields)
            if set(fields) & {"title", "model", "effort", "resume_at", "access", "cache_at", "branch"}:
                self.publish({"kind": "session", "session": self.sessions[sid].public()})

    def add_event(self, sid: str, data: dict) -> dict:
        ts = time.time()
        data = {k: v for k, v in data.items() if v is not None}
        cur = self.db.execute("INSERT INTO events (session, ts, data) VALUES (?, ?, ?)",
                              (sid, ts, json.dumps(data, ensure_ascii=False)))
        self.db.execute("UPDATE sessions SET updated = ? WHERE id = ?", (ts, sid))
        if sid in self.sessions:
            self.sessions[sid].row["updated"] = ts
        event = {"id": cur.lastrowid, "ts": ts, **data}
        self.publish({"session": sid, **event})
        return event

    # ── настройки моста (общие на все сессии) ────────────────────────────────

    def setting(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

    @property
    def auto_compact(self) -> bool:
        return self.setting("auto_compact") == "1"

    @property
    def chrome(self) -> bool:
        return self.setting("chrome") == "1"

    async def restart_idle(self) -> None:
        """Гасит процессы Claude Code, которые сейчас ничего не делают: следующее сообщение поднимет их с новыми
        настройками (resume). Идущий ход, ждущий ответа владельца и фоновые команды не трогаем — подхватят настройку,
        когда процесс погаснет сам (sweep)."""
        for session in list(self.sessions.values()):
            if (session.client and session.status == "idle" and not session.pending and not session.review
                    and (session.row.get("agent") or "claude") == "claude"
                    and not await self._bg_commands(session.client)):
                log.info("[%s] settings changed — closing idle process", session.id)
                await session.close()

    # ── отложенные сообщения ────────────────────────────────────────────────

    def outbox(self, sid: str) -> list[dict]:
        rows = self.db.execute("SELECT data FROM outbox WHERE session = ? ORDER BY ts", (sid,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def outbox_put(self, sid: str, item: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO outbox (qid, session, ts, data) VALUES (?, ?, ?, ?)",
                        (item["qid"], sid, item["ts"], json.dumps(item, ensure_ascii=False)))

    def outbox_drop(self, sid: str, qids) -> None:
        self.db.executemany("DELETE FROM outbox WHERE session = ? AND qid = ?", [(sid, q) for q in qids])

    # ── лимиты подписки (общие на все сессии Claude) ────────────────────────

    def limit_state(self, kind: str, state: dict) -> None:
        self.limits[kind] = {**state, "ts": time.time()}
        self.publish({"kind": "limits", "limits": self.limits})

    def limit_once(self, key: tuple) -> bool:
        if key in self.limit_seen:
            return False
        self.limit_seen.add(key)
        return True

    def limit_rejected(self) -> dict | None:
        """Окно, в которое упёрлись (последнее rejected с будущим обновлением)."""
        now = time.time()
        hit = [v for v in self.limits.values() if v["status"] == "rejected" and (v.get("resets_at") or 0) > now]
        return max(hit, key=lambda v: v["ts"]) if hit else None

    def events(self, sid: str, before: int | None = None, limit: int = 400) -> tuple[list[dict], bool]:
        sql, args = "SELECT id, ts, data FROM events WHERE session = ?", [sid]
        if before:
            sql += " AND id < ?"
            args.append(before)
        rows = self.db.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit + 1)).fetchall()
        more = len(rows) > limit
        out = [{"id": r["id"], "ts": r["ts"], **json.loads(r["data"])} for r in reversed(rows[:limit])]
        return out, more

    def listing(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM sessions WHERE archived = 0 ORDER BY updated DESC LIMIT 200").fetchall()
        out = []
        for row in rows:
            live = self.sessions.get(row["id"])
            out.append(live.public() if live else _session_class(dict(row))(self, dict(row)).public())
        return out

    def create(self, project: str, model: str | None, effort: str | None, agent: str | None = None,
               intro: str | None = None, origin: str | None = None, access: str | None = None,
               rules: dict | None = None, branch: str | None = None, cwd: str | None = None,
               branch_owned: bool = False, visual_boards: bool = True) -> Session:
        """cwd — папка worktree ветки branch (projects.branch_dir, server.py); без неё — папка проекта."""
        card = projects.resolve(project)
        if not card:
            raise BridgeError("no such project")
        cwd = cwd or card["path"]
        agent = agent or "claude"
        if agent not in agents.NAMES:
            raise BridgeError("no such agent")
        base_model, base_effort = agents.defaults(agent)
        model = model if agents.valid_model(agent, model) else base_model
        if not agents.valid_effort(agent, model, effort):
            effort = base_effort if agents.valid_effort(agent, model, base_effort) else ""
        access = access if access in ACCESS else "full"
        rules = agent_rules.clean(rules)
        if rules and agent != "claude":
            raise BridgeError("agent permissions are only for Claude Code")
        if rules:                               # агент знает свои права с первого сообщения
            intro = agent_rules.summary(rules) + (intro or "")
        if card.get("note"):                    # вид проекта (projects.VIEWS): над какой витриной работаем
            intro = card["note"].strip() + "\n\n" + (intro or "")
        sid, now = uuid.uuid4().hex[:12], time.time()
        self.db.execute("INSERT INTO sessions (id, project, project_name, cwd, model, effort, created, updated, agent, "
                        "intro, origin, access, rules, branch, branch_owned) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (sid, card["id"], card["name"], cwd, model, effort, now, now, agent, intro, origin,
                         access, json.dumps(rules, ensure_ascii=False) if rules else None,
                         branch.strip() if branch and cwd != card["path"] else None,
                         1 if (branch_owned and branch and cwd != card["path"]) else 0))
        session = self.get(sid)
        session.visual_boards = bool(visual_boards)
        self.publish({"session": sid, "kind": "session", "session": session.public()})
        return session

    def digest(self, sid: str) -> dict:
        """Выжимка сессии для продолжения в другом агенте: сообщения владельца, итоговые ответы ходов (последний текст
        перед result), изменённые файлы. Логи команд и промежуточные шаги не передаются."""
        rows = self.db.execute("SELECT data FROM events WHERE session = ? ORDER BY id", (sid,)).fetchall()
        mine, answers, files, last = [], [], [], None
        for row in rows:
            ev = json.loads(row["data"])
            k = ev.get("kind")
            if ev.get("parent"):
                continue
            if k == "user" and (ev.get("text") or "").strip():
                mine.append(ev["text"].strip())
            elif k == "text":
                last = ev.get("text") or ""
            elif k == "result":
                if last and last.strip():
                    answers.append(last.strip())
                last = None
            elif k == "tool" and ev.get("name") in EDIT_TOOLS:
                path = (ev.get("input") or {}).get("file_path") or (ev.get("input") or {}).get("notebook_path")
                if path and path not in files:
                    files.append(path)
        if last and last.strip():
            answers.append(last.strip())
        return {"messages": mine, "answers": answers, "files": files}

    def outside(self) -> list[dict]:
        """Сессии Claude Code, начатые не через мост (терминал, VS Code, приложение) и ещё не перенесённые (outside.py)."""
        known = {r["claude_id"] for r in self.db.execute("SELECT claude_id FROM sessions WHERE claude_id IS NOT NULL")}
        return outside.listing(known)

    def adopt(self, claude_id: str) -> tuple[Session, dict]:
        """Перенести сессию из терминала: своя строка с тем же claude_id (продолжение — тем же resume, с полным
        контекстом Claude), история журнала — событиями ленты, название — ai-title Claude Code или начало первого
        сообщения (сайт потом придумывает короткое). Уже перенесённая — та же сессия."""
        row = self.db.execute("SELECT id FROM sessions WHERE claude_id = ?", (claude_id,)).fetchone()
        path = outside.path_of(claude_id)
        item = outside.info(path) if path else None
        if row:
            return self.get(row["id"]), item or {}
        if not item:
            raise BridgeError("no such session")
        try:
            card = projects.add_folder(item["cwd"])
        except ValueError:
            raise BridgeError("this session's folder is gone from the machine") from None
        session = self.create(card["id"], None, None, "claude", origin="terminal")
        rows = []
        for ts, ev in outside.events(path):
            if ev["kind"] == "tool":
                ev["input"] = _trim(ev["input"])
            elif ev["kind"] == "tool_result":
                ev["text"] = _trim(_result_text(ev.pop("content")), TRIM_RESULT)
            ev = {k: v for k, v in ev.items() if v is not None}
            rows.append((session.id, ts or time.time(), json.dumps(ev, ensure_ascii=False)))
        self.db.execute("BEGIN")
        try:
            self.db.executemany("INSERT INTO events (session, ts, data) VALUES (?, ?, ?)", rows)
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        title = item["title"] or item["first"][:70]
        self.update(session.id, claude_id=claude_id, cwd=item["cwd"], title=title)
        last = rows[-1][1] if rows else item["updated"]
        first = rows[0][1] if rows else last
        self.db.execute("UPDATE sessions SET created = ?, updated = ? WHERE id = ?", (first, last, session.id))
        session.row.update(created=first, updated=last)
        self.publish({"session": session.id, "kind": "session", "session": session.public()})
        return session, item

    def handoff(self, sid: str, agent: str, model: str | None = None, effort: str | None = None) -> Session:
        """Продолжить сессию в другом агенте: новая сессия в том же проекте с выжимкой этой."""
        old = self.get(sid)
        row = old.row
        if agent not in agents.NAMES:
            raise BridgeError("no such agent")
        d = self.digest(sid)
        cwd = row["cwd"]
        rel = [p[len(cwd) + 1:] if p.startswith(cwd + "/") else p for p in d["files"]]
        name = agents.NAMES.get(row.get("agent") or "claude", "another agent")
        parts = [f"[Continuing the conversation “{row['title'] or 'New session'}” from {name} in the same project ({cwd}). What happened:"]
        if d["messages"]:
            parts.append("Owner's messages:\n" + "\n".join(f"{n}. {_trim(t, 1500)}" for n, t in
                                                           enumerate(d["messages"][-20:], 1)))
        if d["answers"]:
            parts.append("Agent's final answers:\n" + "\n\n".join(f"— {_trim(t, 3000)}" for t in d["answers"][-6:]))
        if rel:
            parts.append("Changed files: " + ", ".join(rel[:60]))
        parts.append("Command logs are not included — if you need them, check yourself (git status, git diff, git log).]\n\n"
                     "New message from the owner:\n")
        session = self.create(row["project"], model, effort, agent, intro="\n\n".join(parts), origin=sid,
                              access=old.access, branch=row.get("branch"), cwd=row["cwd"],
                              branch_owned=bool(row.get("branch_owned")))
        session_title = (row["title"] + " (2)") if row["title"] else ""
        self.update(session.id, title=session_title[:120])
        self.add_event(session.id, {"kind": "handoff", "from": sid, "from_title": row["title"] or "",
                                    "from_agent": row.get("agent") or "claude", "messages": len(d["messages"]),
                                    "answers": len(d["answers"]), "files": rel[:60]})
        self.add_event(sid, {"kind": "note", "code": "continued", "agent": agents.NAMES[agent], "title": session_title,
                             "text": f"Continued in {agents.NAMES[agent]}: “{session_title}”",
                             "to": session.id})
        return session

    def handoff_pack(self, sid: str) -> dict:
        """Собрать пакет переноса сессии на другую машину: выжимка контекста + незакоммиченный git-патч."""
        from . import local_tools
        old = self.get(sid)
        row = old.row
        d = self.digest(sid)
        cwd = row["cwd"]
        rel = [p[len(cwd) + 1:] if p.startswith(cwd + "/") else p for p in d["files"]]
        git_pack = local_tools.ws_git_export_patch(cwd)
        return {
            "from_sid": sid,
            "title": row["title"] or "",
            "agent": row.get("agent") or "claude",
            "agent_name": agents.NAMES.get(row.get("agent") or "claude", "another agent"),
            "project": row["project"],
            "project_name": row.get("project_name") or row["project"],
            "branch": row.get("branch") or git_pack.get("branch") or "",
            "access": old.access,
            "messages": [_trim(t, 1500) for t in d["messages"][-20:]],
            "answers": [_trim(t, 3000) for t in d["answers"][-6:]],
            "files": rel[:60],
            "git": git_pack,
        }

    def handoff_receive(self, project: str, agent: str, pack: dict, *, model: str | None = None,
                        effort: str | None = None, branch: str | None = None, cwd: str | None = None,
                        branch_owned: bool = False, patch_result: dict | None = None) -> Session:
        """Принять перенесённую с другой машины сессию: создать сессию с контекстом и статусом патча."""
        if agent not in agents.NAMES:
            raise BridgeError("no such agent")
        from_machine = str(pack.get("from_machine_name") or pack.get("from_machine") or "another machine")
        from_agent = str(pack.get("agent_name") or pack.get("agent") or "another agent")
        from_title = str(pack.get("title") or "New session")
        parts = [f"[Transferred session “{from_title}” from {from_agent} on {from_machine}. What happened:"]
        msgs = [str(m) for m in (pack.get("messages") or []) if m]
        ans = [str(a) for a in (pack.get("answers") or []) if a]
        files = [str(f) for f in (pack.get("files") or []) if f]
        if msgs:
            parts.append("Owner's messages:\n" + "\n".join(f"{n}. {_trim(t, 1500)}" for n, t in enumerate(msgs[-20:], 1)))
        if ans:
            parts.append("Agent's final answers:\n" + "\n\n".join(f"— {_trim(t, 3000)}" for t in ans[-6:]))
        if files:
            parts.append("Changed files: " + ", ".join(files[:60]))
        if patch_result:
            if patch_result.get("applied"):
                extra = []
                if patch_result.get("patch_applied"):
                    extra.append("uncommitted git diff applied")
                if patch_result.get("untracked_written"):
                    extra.append(f"{len(patch_result['untracked_written'])} untracked file(s) copied")
                parts.append("Working tree transfer: " + ", ".join(extra) + ".")
            if patch_result.get("warnings"):
                parts.append("Transfer warnings: " + "; ".join(str(w) for w in patch_result["warnings"][:5]))
        parts.append("Check git status / git diff if needed before editing.]\n\nNew message from the owner:\n")
        session = self.create(project, model, effort, agent, intro="\n\n".join(parts),
                              access=pack.get("access"), branch=branch, cwd=cwd, branch_owned=branch_owned)
        title = str(pack.get("title") or "").strip()
        if title:
            self.update(session.id, title=title[:120])
        self.add_event(session.id, {
            "kind": "handoff",
            "from": str(pack.get("from_sid") or ""),
            "from_title": title,
            "from_agent": str(pack.get("agent") or "claude"),
            "from_machine": from_machine,
            "messages": len(msgs),
            "answers": len(ans),
            "files": files[:60],
            "patch_applied": bool(patch_result and patch_result.get("applied")),
        })
        return session

    async def delete(self, sid: str) -> None:
        session = self.get(sid)
        cwd = session.row.get("cwd")
        branch_owned = bool(session.row.get("branch_owned"))
        await session.term_kill()
        await session.close()
        for kind, fut in list(session.pending.values()):
            if kind == "payment" and not fut.done():
                fut.set_result(None)
        self.db.execute("UPDATE sessions SET archived = 1, resume_at = NULL WHERE id = ?", (sid,))
        self.db.execute("DELETE FROM outbox WHERE session = ?", (sid,))
        # лента и файлы удалённой сессии больше не открываются — не храним (карточка остаётся для handoff)
        self.db.execute("DELETE FROM events WHERE session = ?", (sid,))
        shutil.rmtree(os.path.join(FILES_DIR, sid), ignore_errors=True)
        self.sessions.pop(sid, None)
        self.publish({"session": sid, "kind": "deleted"})
        try:
            await self._cleanup_session_worktree(sid, cwd, branch_owned)
        except Exception:  # noqa: BLE001
            log.exception("[%s] worktree cleanup", sid)

    def _active_worktree_state(self) -> tuple[set[str], set[str]]:
        """(realpath папок cwd активных сессий, имена веток активных сессий)."""
        rows = self.db.execute("SELECT cwd, branch FROM sessions WHERE archived = 0").fetchall()
        cwds = {os.path.realpath(r["cwd"]) for r in rows if r["cwd"]}
        branches = {r["branch"] for r in rows if r["branch"]}
        return cwds, branches

    async def _cleanup_session_worktree(self, sid: str, cwd: str | None, branch_owned: bool) -> dict | None:
        """Если удалённая сессия жила в своём worktree и он больше никем не занят — убрать, когда чисто и всё слито."""
        if not cwd or not projects.is_managed_worktree(cwd):
            if projects.is_missing_worktree(cwd) and (branch_owned or projects.is_auto_worktree_dir(cwd)):
                row = self.db.execute("SELECT project, branch FROM sessions WHERE id = ?", (sid,)).fetchone()
                await asyncio.to_thread(projects.drop_session_branch, row["project"], row["branch"],
                                        self._active_worktree_state()[1])
            return None
        active_cwds, active_branches = self._active_worktree_state()
        if os.path.realpath(cwd) in active_cwds:
            return None
        delete_branch = branch_owned or projects.is_auto_worktree_dir(cwd)
        res = await asyncio.to_thread(projects.cleanup_worktree, cwd,
                                      delete_branch=delete_branch, active_branches=active_branches)
        if res.get("removed_worktree"):
            log.info("[%s] cleaned worktree %s (branch=%s)", sid, cwd, res.get("removed_branch") or "-")
        elif res.get("reason") not in ("not_managed", "skipped"):
            log.info("[%s] kept worktree %s (%s)", sid, cwd, res.get("reason"))
        return res

    async def _gc_worktrees(self) -> list[dict]:
        """Фоновая уборка чистых и вмерженных worktree от архивных/осиротевших сессий."""
        active_cwds, active_branches = self._active_worktree_state()
        rows = self.db.execute("SELECT cwd, branch_owned FROM sessions WHERE archived = 1").fetchall()
        archived_owned: dict[str, bool] = {}
        for r in rows:
            if not r["cwd"]:
                continue
            real = os.path.realpath(r["cwd"])
            archived_owned[real] = archived_owned.get(real, False) or bool(r["branch_owned"])
        cleaned = await asyncio.to_thread(projects.gc_worktrees, active_cwds, archived_owned, active_branches)
        for item in cleaned:
            log.info("[gc] cleaned worktree %s (branch=%s)", item["cwd"], item.get("removed_branch") or "-")
        return cleaned + await self._gc_idle_worktrees()

    def _idle_worktrees(self) -> dict[str, list[str]]:
        """worktree → его открытые сессии, если все они молчат дольше WORKTREE_IDLE_SEC и ничего не держат."""
        by_cwd: dict[str, list] = {}
        for r in self.db.execute("SELECT id, cwd, updated, active_turn, resume_at FROM sessions WHERE archived = 0"):
            if projects.is_managed_worktree(r["cwd"]):
                by_cwd.setdefault(os.path.realpath(r["cwd"]), []).append(r)
        old, mono = time.time() - WORKTREE_IDLE_SEC, time.monotonic()

        def idle(r) -> bool:
            if r["updated"] > old or r["active_turn"] or r["resume_at"]:
                return False
            s = self.sessions.get(r["id"])
            return not s or not (s.client or s.status != "idle" or s.pending or s.outbox or s.shells or s.review
                                 or (s._term or {}).get("alive") or mono - s.last_active < WORKTREE_IDLE_SEC)
        return {cwd: [r["id"] for r in rows] for cwd, rows in by_cwd.items() if all(idle(r) for r in rows)}

    async def _gc_idle_worktrees(self) -> list[dict]:
        """Чистые вмерженные worktree давно молчащих открытых сессий: папку убираем, ветку и сессию оставляем."""
        if WORKTREE_IDLE_SEC <= 0:
            return []
        cleaned = []
        for cwd in self._idle_worktrees():
            async with self.wt_lock:
                sids = self._idle_worktrees().get(cwd)      # пока ждали, в сессию могли написать
                if not sids:
                    continue
                res = await asyncio.to_thread(projects.cleanup_worktree, cwd, restorable=True)
                if not res["removed_worktree"]:
                    log.info("[gc] kept idle worktree %s (%s)", cwd, res["reason"])
                    continue
                for sid in sids:                            # вернуть — на той ветке, что была в папке
                    self.db.execute("UPDATE sessions SET branch = ? WHERE id = ?", (res["branch"], sid))
                    if sid in self.sessions:
                        self.sessions[sid].row["branch"] = res["branch"]
                log.info("[gc] cleaned idle worktree %s (branch=%s kept)", cwd, res["branch"])
                cleaned.append(res)
        return cleaned

    # ── файлы сессии: DATA/files/<сессия>/<fid>-<имя> ───────────────────────

    def _file_dir(self, sid: str) -> str:
        path = os.path.join(FILES_DIR, sid)
        os.makedirs(path, exist_ok=True)
        return path

    def save_file(self, sid: str, name: str, data: bytes) -> dict:
        """Файл владельца (или копия файла с сервера) → {fid, name, mime, size, path}."""
        if len(data) > MAX_FILE:
            raise BridgeError("file is larger than 50 MB")
        name = os.path.basename(name or "file").strip().replace("/", "_")[:120] or "file"
        name = "".join(ch for ch in name if ch.isprintable()) or "file"
        fid = uuid.uuid4().hex[:16]
        path = os.path.join(self._file_dir(sid), f"{fid}-{name}")
        with open(path, "wb") as f:
            f.write(data)
        return {"fid": fid, "name": name, "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
                "size": len(data), "path": path}

    def store_file(self, sid: str, src: str) -> dict:
        if not os.path.isfile(src):
            raise BridgeError(f"no file {src}")
        if os.path.getsize(src) > MAX_FILE:
            raise BridgeError("file is larger than 50 MB")
        with open(src, "rb") as f:
            data = f.read()
        same = self._same_file(sid, data)
        info = self.save_file(sid, os.path.basename(src), data)
        if same:
            self._link_copy(same, info["path"])
        return info

    def _same_file(self, sid: str, data: bytes) -> str | None:
        """Файл этой же сессии с тем же содержимым: агент присылает один ролик много раз."""
        if len(data) < DEDUPE_MIN:
            return None
        folder = self._file_dir(sid)
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            try:
                if os.path.isfile(path) and os.path.getsize(path) == len(data):
                    with open(path, "rb") as f:
                        if f.read() == data:
                            return path
            except OSError:
                continue
        return None

    @staticmethod
    def _link_copy(same: str, path: str) -> None:
        """Копия → жёсткая ссылка на прежний файл. Не умеет файловая система — остаётся обычная копия."""
        tmp = path + ".link"
        try:
            os.link(same, tmp)
            os.utime(tmp)            # срок хранения — от последнего показа
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def file_info(self, sid: str, fid: str) -> dict | None:
        if not fid or not all(c in "0123456789abcdef" for c in fid):
            return None
        folder = os.path.join(FILES_DIR, sid)
        try:
            names = [n for n in os.listdir(folder) if n.startswith(fid + "-")]
        except OSError:
            return None
        if not names:
            return None
        path = os.path.join(folder, names[0])
        name = names[0][len(fid) + 1:]
        return {"fid": fid, "name": name, "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
                "size": os.path.getsize(path), "path": path}

    # ── живой поток ─────────────────────────────────────────────────────────

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.subscribers.discard(queue)

    def publish(self, event: dict) -> None:
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"kind": "resync"})

    @staticmethod
    async def _bg_commands(client) -> int:
        """Сколько фоновых команд у процесса Claude (bg_list). Windows и неизвестный процесс — 0: там гасим, как раньше."""
        return len(await bg_list(client))

    async def sweep(self) -> None:
        """Гасит процессы, которые молчат IDLE_CLOSE_SEC и ничего не ждут; продолжает сессии, ждавшие лимита."""
        while True:
            await asyncio.sleep(30)
            due = self.db.execute("SELECT id FROM sessions WHERE resume_at IS NOT NULL AND resume_at <= ? "
                                  "AND archived = 0", (time.time(),)).fetchall()
            for row in due:
                try:
                    session = self.get(row["id"])
                    log.info("[%s] limit — resuming", session.id)
                    await session.resume(auto=True)
                except Exception:  # noqa: BLE001
                    log.exception("[%s] resume", row["id"])
                    self.update(row["id"], resume_at=None)
            try:
                await self._auto_compact()
            except Exception:  # noqa: BLE001
                log.exception("auto compact")
            now = time.monotonic()
            if self._last_wt_gc == 0.0 or now - self._last_wt_gc >= WORKTREE_GC_SEC:
                self._last_wt_gc = now
                try:
                    await self._gc_worktrees()
                except Exception:  # noqa: BLE001
                    log.exception("worktree gc")
            for session in list(self.sessions.values()):
                if (session.client and session.row.get("snoozed") and session.status == "waiting"
                        and not any(k == "payment" for k, _ in session.pending.values())
                        and now - session.last_active > IDLE_CLOSE_SEC):
                    log.info("[%s] snoozed and waiting — closing", session.id)
                    await session.close()
                    continue
                if (session.client and session.status == "idle" and not session.pending
                        and now - session.last_active > IDLE_CLOSE_SEC):
                    if session.review:          # облачная проверка: её находки придут только в живой процесс
                        if session.review["until"] > time.time():
                            continue
                        log.info("[%s] ultrareview: no findings in %d min — closing", session.id, REVIEW_MAX_SEC // 60)
                        session.review = None
                    bg = await self._bg_commands(session.client)
                    if bg and now - session.last_active < BG_MAX_SEC:
                        if not getattr(session, "bg_logged", False):
                            log.info("[%s] idle with %d background commands — keeping it up", session.id, bg)
                            session.bg_logged = True
                        continue
                    log.info("[%s] idle — closing", session.id)
                    session.bg_logged = False
                    if bg:
                        session._event({"kind": "note", "code": "bg_stopped"})     # текст — на языке сайта (server.js noteText)
                    await session.close()

    async def _auto_compact(self) -> None:
        """Автосжатие: кэш контекста подписки (час) кончается через AUTO_COMPACT_LEAD_SEC — /compact, пока сжатие ещё
        читает контекст из кэша; следующее сообщение пойдёт с коротким контекстом, а не запишет весь заново. Кэш на
        5 минут (ключ API, докупка сверх лимита) не трогаем — сжимали бы сразу после каждого хода. По одному сроку кэша —
        одна попытка: не вышло (лимит, ошибка) — до следующего хода не повторяем."""
        if not self.auto_compact:
            return
        now = time.time()
        rows = self.db.execute(
            "SELECT id, cache_at FROM sessions WHERE archived = 0 AND agent = 'claude' AND cache_ttl >= 3600 "
            "AND snoozed = 0 AND ctx_tokens >= ? AND cache_at + cache_ttl - ? BETWEEN 0 AND ?",
            (AUTO_COMPACT_MIN_TOKENS, now, AUTO_COMPACT_LEAD_SEC)).fetchall()
        for row in rows:
            if self.auto_compacted.get(row["id"]) == row["cache_at"]:
                continue
            self.auto_compacted[row["id"]] = row["cache_at"]
            session = self.get(row["id"])
            if session.status != "idle" or session.pending or session.outbox or self.limit_rejected():
                continue
            log.info("[%s] cache expires soon — auto compact", session.id)
            session._event({"kind": "note", "code": "auto_compact"})      # текст — на языке сайта (server.js noteText)
            await session.compact()

    async def close_idle_agent(self, agent: str) -> None:
        """После успешного входа в агента гасим его простаивающие процессы, чтобы следующий ход поднялся с новым
        входом и свежезагруженными коннекторами."""
        for session in list(self.sessions.values()):
            if (session.row.get("agent") or "claude") != agent:
                continue
            if not session.client or session.status != "idle" or session.pending or session.review:
                continue
            if agent == "claude" and await self._bg_commands(session.client):
                continue
            log.info("[%s] %s signed in — closing idle process to reload auth", session.id, agent)
            await session.close()

    def _turn_interrupted(self, sid: str) -> tuple[bool, dict | None]:
        """Проверяет по последним событиям ленты, действительно ли ход оборвался посреди работы
        (не закончился result/error/limit и не ждёт ответа на question/permission/secret)."""
        rows = self.db.execute(
            "SELECT data FROM events WHERE session = ? ORDER BY id DESC LIMIT 40", (sid,)
        ).fetchall()
        if not rows:
            return False, None
        evs = [json.loads(r["data"]) for r in rows]
        if evs[0].get("kind") in ("result", "error", "limit", "question", "permission", "secret"):
            return False, None
        answered_rids: set[str] = set()
        last_user: dict | None = None
        for ev in evs:
            k = ev.get("kind")
            if k in ("result", "error", "limit"):
                break
            if k in ("answer", "permit", "secret_done") and ev.get("rid"):
                answered_rids.add(ev["rid"])
            elif k in ("question", "permission", "secret"):
                rid = ev.get("rid")
                if not rid or rid not in answered_rids:
                    return False, None
            elif k == "user" and last_user is None:
                last_user = ev
        return True, last_user

    async def recover_interrupted(self, delay: float = RECOVER_DELAY_SEC, stagger: float = RECOVER_STAGGER_SEC) -> int:
        """После падения/рестарта моста автоматически продолжает сессии, которые были в status='running'.
        Сбрасывает active_turn сразу, ограничивает возраст (RECOVER_MAX_AGE_SEC) и число попыток подряд
        (RECOVER_MAX_ATTEMPTS), чтобы одна падающая задача не завела бесконечный цикл рестартов."""
        now = time.time()
        rows = self.db.execute(
            "SELECT id, active_turn, recover_count, resume_at, claude_id, agent FROM sessions "
            "WHERE archived = 0 AND active_turn IS NOT NULL ORDER BY active_turn DESC"
        ).fetchall()
        if not rows:
            return 0
        candidates: list[tuple[str, dict | None]] = []
        for r in rows:
            sid = r["id"]
            self.db.execute("UPDATE sessions SET active_turn = NULL WHERE id = ?", (sid,))
            if sid in self.sessions:
                self.sessions[sid].row["active_turn"] = None
            if r["resume_at"] or (now - float(r["active_turn"] or 0)) > RECOVER_MAX_AGE_SEC:
                continue
            interrupted, last_user = self._turn_interrupted(sid)
            if not interrupted:
                continue
            candidates.append((sid, last_user))
        if not candidates:
            return 0
        if delay > 0:
            await asyncio.sleep(delay)
        resumed = 0
        for idx, (sid, last_user) in enumerate(candidates):
            if idx > 0 and stagger > 0:
                await asyncio.sleep(stagger)
            try:
                session = self.get(sid)
            except BridgeError:
                continue
            if session.status != "idle":
                continue
            attempts = int(session.row.get("recover_count") or 0)
            if attempts >= RECOVER_MAX_ATTEMPTS:
                log.warning("[%s] interrupted %d times in a row — pausing auto-continue", sid, attempts)
                session._event({
                    "kind": "note", "code": "restart_limit",
                    "text": "Bridge restarted repeatedly — send a message to continue",
                })
                continue
            self.update(sid, recover_count=attempts + 1)
            session._event({
                "kind": "note", "code": "bridge_restarted",
                "text": "Bridge restarted — continuing automatically",
            })
            log.info("[%s] bridge restarted mid-turn — auto-continuing (attempt %d/%d)",
                     sid, attempts + 1, RECOVER_MAX_ATTEMPTS)
            try:
                ready = [q for q in session.outbox if not q.get("hold")]
                has_thread = bool(session.row.get("claude_id")) or (session.row.get("agent") or "claude") == "pi"
                if has_thread:
                    await session._flush(ready, lead=RESTART_RESUME, emit_resume=False)
                elif last_user:
                    orig_text = str(last_user.get("text") or "").strip()
                    orig_files = [
                        f for f in (self.file_info(sid, x.get("fid")) for x in (last_user.get("files") or []) if isinstance(x, dict))
                        if f
                    ]
                    if not orig_text and not orig_files and not ready:
                        continue
                    lead = RESTART_FIRST_TURN + (f"\n\n{orig_text}" if orig_text else "")
                    if orig_files:
                        lead += "\n\nFiles from the owner:\n" + "\n".join(
                            f"- {f['path']} ({f['name']}, {f['mime']})" for f in orig_files
                        )
                    if ready:
                        await session._flush(ready, lead=lead, emit_resume=False)
                    else:
                        session.turn_failed = session.stopped = session.close_after_turn = False
                        images = [f["path"] for f in orig_files if f["mime"].startswith("image/")]
                        prompt = session._with_intro(lead) + session._access_note()
                        session._live({"kind": "session", "session": session.public()})
                        await session._submit(prompt, images)
                else:
                    continue
                resumed += 1
            except Exception:  # noqa: BLE001
                log.exception("[%s] auto-continue after restart failed", sid)
        return resumed

    async def shutdown(self) -> None:
        self.shutting_down = True
        for session in list(self.sessions.values()):
            await session.term_kill()
            if session.client:
                await session.close()


def _session_class(row: dict):
    agent = row.get("agent") or "claude"
    if agent == "codex":
        from .codex_session import CodexSession
        return CodexSession
    if agent in agents.ACP:
        from .acp_session import AcpSession
        return AcpSession
    if agent == "pi":
        from .pi_session import PiSession
        return PiSession
    return Session
