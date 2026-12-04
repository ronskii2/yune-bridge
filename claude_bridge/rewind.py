"""Откат (rewind) сессии Claude Code до выбранного сообщения или вопроса (AskUserQuestion).

Claude Code пишет транскрипт каждой сессии в ~/.claude/projects/<папка>/<claude_id>.jsonl. Здесь форкаем транскрипт
в новый session_id (с перевыпуском UUID и сохранением цепочки parentUuid — тем же алгоритмом, что
claude_agent_sdk.fork_session, но без привязки к версии SDK на машине):
  - fork_before_user   — обрезка строго до выбранного сообщения пользователя (для переделки с этого места);
  - fork_for_question  — обрезка по AskUserQuestion (tool_use_id = rid) с подменой ответа прямо в tool_result
                         нового транскрипта, чтобы старый случайный клик полностью исчез из контекста Claude.
"""
from __future__ import annotations

import copy
import json
import os
import uuid as uuid_mod
from datetime import datetime, timezone
from typing import Any

from . import outside

TRANSCRIPT_TYPES = frozenset({"user", "assistant", "attachment", "system", "progress"})


def _parse_transcript(path: str, session_id: str) -> tuple[list[dict[str, Any]], list[Any]]:
    transcript: list[dict[str, Any]] = []
    content_replacements: list[Any] = []
    with open(path, "rb") as f:
        raw = f.read()
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        etype = entry.get("type")
        if etype in TRANSCRIPT_TYPES and isinstance(entry.get("uuid"), str):
            if not entry.get("isSidechain"):
                transcript.append(entry)
        elif (
            etype == "content-replacement"
            and entry.get("sessionId") == session_id
            and isinstance(entry.get("replacements"), list)
        ):
            content_replacements.extend(entry["replacements"])
    return transcript, content_replacements


def _has_tool_result(entry: dict[str, Any]) -> bool:
    content = (entry.get("message") or {}).get("content")
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    )


def _has_tool_use(entry: dict[str, Any]) -> bool:
    content = (entry.get("message") or {}).get("content")
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_use" for b in content
    )


def _is_human_user(entry: dict[str, Any]) -> bool:
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    if _has_tool_result(entry):
        return False
    return bool(outside.user_text(entry.get("message")))


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _safe_cutoff_before(transcript: list[dict[str, Any]], idx: int) -> int:
    """Последняя годная запись строго до idx: пропускаем progress и незакрытые tool_use."""
    # Собираем все закрытые tool_use_id строго до idx
    answered_tools: set[str] = set()
    for e in transcript[:idx]:
        content = (e.get("message") or {}).get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id"):
                    answered_tools.add(str(b["tool_use_id"]))
    j = idx - 1
    while j >= 0:
        e = transcript[j]
        if e.get("type") == "progress":
            j -= 1
            continue
        # Не оставляем незакрытый tool_use (и thinking того же message.id перед ним)
        content = (e.get("message") or {}).get("content")
        if e.get("type") == "assistant" and isinstance(content, list):
            dangling = any(
                isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("id") or "") not in answered_tools
                for b in content
            )
            if dangling:
                mid = (e.get("message") or {}).get("id")
                j -= 1
                while j >= 0 and mid and (transcript[j].get("message") or {}).get("id") == mid:
                    j -= 1
                continue
        return j
    return -1


def _write_fork(
    source_path: str,
    source_id: str,
    sliced: list[dict[str, Any]],
    content_replacements: list[Any],
    title: str | None = None,
) -> str:
    writable = [e for e in sliced if e.get("type") != "progress"]
    if not writable:
        raise ValueError("nothing to fork")
    uuid_map = {e["uuid"]: str(uuid_mod.uuid4()) for e in sliced}
    by_uuid = {e["uuid"]: e for e in sliced}
    forked_id = str(uuid_mod.uuid4())
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    lines: list[str] = []

    for i, orig in enumerate(writable):
        new_uuid = uuid_map[orig["uuid"]]
        new_parent: str | None = None
        pid = orig.get("parentUuid")
        while pid:
            parent = by_uuid.get(pid)
            if not parent:
                break
            if parent.get("type") != "progress":
                new_parent = uuid_map.get(pid)
                break
            pid = parent.get("parentUuid")
        logical = orig.get("logicalParentUuid")
        new_logical = uuid_map.get(logical) if logical else logical
        forked = {
            **orig,
            "uuid": new_uuid,
            "parentUuid": new_parent,
            "logicalParentUuid": new_logical,
            "sessionId": forked_id,
            "timestamp": now if i == len(writable) - 1 else orig.get("timestamp", now),
            "isSidechain": False,
            "forkedFrom": {"sessionId": source_id, "messageUuid": orig["uuid"]},
        }
        src_asst = orig.get("sourceToolAssistantUUID")
        if src_asst and src_asst in uuid_map:
            forked["sourceToolAssistantUUID"] = uuid_map[src_asst]
        else:
            forked.pop("sourceToolAssistantUUID", None)
        for key in ("teamName", "agentName", "slug"):
            forked.pop(key, None)
        lines.append(json.dumps(forked, ensure_ascii=False, separators=(",", ":")))

    if content_replacements:
        lines.append(json.dumps({
            "type": "content-replacement",
            "sessionId": forked_id,
            "replacements": content_replacements,
            "uuid": str(uuid_mod.uuid4()),
            "timestamp": now,
        }, ensure_ascii=False, separators=(",", ":")))

    if title and title.strip():
        lines.append(json.dumps({
            "type": "custom-title",
            "sessionId": forked_id,
            "customTitle": title.strip()[:120],
            "uuid": str(uuid_mod.uuid4()),
            "timestamp": now,
        }, ensure_ascii=False, separators=(",", ":")))

    fork_path = os.path.join(os.path.dirname(source_path), f"{forked_id}.jsonl")
    fd = os.open(fork_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, ("\n".join(lines) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return forked_id


def fork_before_user(
    claude_id: str,
    user_index: int,
    user_text: str = "",
    target_uuid: str | None = None,
    title: str | None = None,
) -> str | None:
    """Форкнуть сессию строго до сообщения пользователя. None — это первое сообщение (нужна чистая сессия)."""
    if user_index <= 0 and not target_uuid:
        return None
    path = outside.path_of(claude_id)
    if not path:
        raise FileNotFoundError("session history not found")
    transcript, replacements = _parse_transcript(path, claude_id)
    if not transcript:
        return None

    target_idx: int | None = None
    if target_uuid:
        for i, e in enumerate(transcript):
            if e.get("uuid") == target_uuid:
                target_idx = i
                break

    if target_idx is None:
        humans = [(i, _norm(outside.user_text(e.get("message")))) for i, e in enumerate(transcript) if _is_human_user(e)]
        needle = _norm(user_text)[:80]
        if 0 <= user_index < len(humans):
            cand_idx, cand_txt = humans[user_index]
            if not needle or needle in cand_txt or cand_txt.startswith(needle[:40]):
                target_idx = cand_idx
        if target_idx is None and needle:
            # Сдвиг из-за системных/свёрнутых сообщений — ищем ближайшего совпавшего по тексту
            matches = [i for i, txt in humans if needle in txt or txt.startswith(needle[:40])]
            if matches:
                want = humans[min(user_index, len(humans) - 1)][0] if humans else 0
                target_idx = min(matches, key=lambda idx: abs(idx - want))
        if target_idx is None and 0 <= user_index < len(humans):
            target_idx = humans[user_index][0]

    if target_idx is None:
        raise ValueError("message not found in session history")

    cutoff = _safe_cutoff_before(transcript, target_idx)
    if cutoff < 0:
        return None
    return _write_fork(path, claude_id, transcript[: cutoff + 1], replacements, title=title)


def format_ask_result(answers: dict[str, str]) -> str:
    """Формат tool_result AskUserQuestion, который ожидает Claude Code."""
    pairs = ", ".join(f'"{q}"="{a}"' for q, a in answers.items())
    return f"Your questions have been answered: {pairs}. You can now continue with these answers in mind."


def fork_for_question(
    claude_id: str,
    rid: str,
    answers: dict[str, str],
    title: str | None = None,
) -> tuple[str | None, str]:
    """Форкнуть сессию на вопросе AskUserQuestion (tool_use_id = rid) с новыми ответами.

    Возвращает (new_claude_id, mode):
      mode == "answered" — tool_result найден и перезаписан новым ответом, старый ответ полностью удалён из контекста;
      mode == "prompt"   — вопрос был без tool_result (прерванный/устаревший), обрезано до вопроса, ответ шлём репликой.
    """
    path = outside.path_of(claude_id)
    if not path:
        raise FileNotFoundError("session history not found")
    transcript, replacements = _parse_transcript(path, claude_id)
    if not transcript:
        raise ValueError("session history is empty")

    ask_idx: int | None = None
    res_idx: int | None = None
    for i, e in enumerate(transcript):
        content = (e.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        if e.get("type") == "assistant" and ask_idx is None:
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id") == rid:
                    ask_idx = i
                    break
        elif e.get("type") == "user" and res_idx is None:
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == rid:
                    res_idx = i
                    break

    if res_idx is not None:
        # Если в том же сообщении ассистента были соседние tool_use — включаем их tool_result, чтобы не было висячих вызовов
        cutoff = res_idx
        ask_mid = (transcript[ask_idx].get("message") or {}).get("id") if ask_idx is not None else None
        if ask_mid:
            sibling_ids = {
                str(b.get("id"))
                for e in transcript[: res_idx + 1]
                if e.get("type") == "assistant" and (e.get("message") or {}).get("id") == ask_mid
                for b in ((e.get("message") or {}).get("content") or [])
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")
            }
            if len(sibling_ids) > 1:
                for k in range(res_idx + 1, len(transcript)):
                    content = (transcript[k].get("message") or {}).get("content")
                    if transcript[k].get("type") == "user" and isinstance(content, list) and any(
                        isinstance(b, dict) and b.get("type") == "tool_result" and str(b.get("tool_use_id")) in sibling_ids
                        for b in content
                    ):
                        cutoff = k
                    elif transcript[k].get("type") in ("assistant", "user"):
                        break

        sliced = list(transcript[: cutoff + 1])
        patched = copy.deepcopy(sliced[res_idx])
        new_text = format_ask_result(answers)
        for b in (patched.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == rid:
                b["content"] = new_text
                b.pop("is_error", None)
        if isinstance(patched.get("toolUseResult"), dict):
            patched["toolUseResult"]["answers"] = dict(answers)
        sliced[res_idx] = patched
        return _write_fork(path, claude_id, sliced, replacements, title=title), "answered"

    if ask_idx is not None:
        # Вопрос не был закрыт tool_result — откатываемся строго до всего сообщения ассистента с этим вопросом
        mid = (transcript[ask_idx].get("message") or {}).get("id")
        start = ask_idx
        while start > 0 and mid and (transcript[start - 1].get("message") or {}).get("id") == mid:
            start -= 1
        cutoff = _safe_cutoff_before(transcript, start)
        if cutoff < 0:
            return None, "prompt"
        return _write_fork(path, claude_id, transcript[: cutoff + 1], replacements, title=title), "prompt"

    raise ValueError("question not found in session history")
