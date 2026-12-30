#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读对接 OpenAI Codex 本地会话（CODEX_HOME / ~/.codex）。

存储来源（实测 Codex 0.147.0）：
- 索引库 state_<N>.sqlite 的 threads 表：id、rollout_path、cwd（可能带 \\?\\ 前缀）、
  title、first_user_message、tokens_used、created_at_ms、updated_at_ms；
- 事件流 sessions/YYYY/MM/DD/rollout-...-<uuid>.jsonl：首行 session_meta，之后是
  turn_context、event_msg（task_started / user_message / item_completed / token_count /
  task_complete / turn_aborted 等）与 response_item（message / function_call / function_call_output 等）。

注意：Codex 会把 <INSTRUCTIONS> / <environment_context> / <skills_instructions> 包成
role=user 的 response_item 写进 rollout，匹配首条 prompt 时必须过滤这些系统包装段。
所有 SQLite 连接均以 mode=ro 只读打开，绝不写 Codex 的任何文件。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .atomcode_sessions import prompt_matches

_SESSION_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_WRAPPER_TAG_RE = re.compile(
    r"<(INSTRUCTIONS|environment_context|skills_instructions|user_instructions)>\s*.*?\s*</\1>",
    re.IGNORECASE | re.DOTALL,
)
_STATE_DB_RE = re.compile(r"^state_(\d+)\.sqlite$")


def default_codex_home() -> Path:
    override = os.environ.get("CODEX_HOME", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".codex"


def is_safe_session_id(value: Any) -> bool:
    return bool(isinstance(value, str) and _SESSION_ID_RE.match(value))


def _home(codex_home: Optional[Path]) -> Path:
    return Path(codex_home).expanduser() if codex_home is not None else default_codex_home()


def _strip_win_prefix(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _norm_dir(value: Any) -> str:
    text = _strip_win_prefix(value).replace("/", os.sep).replace("\\", os.sep)
    if not text:
        return ""
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))


def _to_ms(value: Any) -> int:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = int(value)
        return n if n > 10_000_000_000 else max(0, n * 1000)
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return int(datetime.fromisoformat(text).timestamp() * 1000)
    except ValueError:
        return 0


def _state_db(codex_home: Optional[Path]) -> Optional[Path]:
    root = _home(codex_home)
    candidates = []
    try:
        for path in root.glob("state_*.sqlite"):
            m = _STATE_DB_RE.match(path.name)
            if m and path.is_file():
                candidates.append((int(m.group(1)), path))
    except OSError:
        return None
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def _connect_state(codex_home: Optional[Path]) -> Optional[sqlite3.Connection]:
    path = _state_db(codex_home)
    if path is None:
        return None
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=0.5)
        con.row_factory = sqlite3.Row
        return con
    except (OSError, sqlite3.Error):
        return None


def _iter_threads(codex_home: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    con = _connect_state(codex_home)
    if con is None:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    try:
        for row in con.execute("SELECT * FROM threads").fetchall():
            data = dict(row)
            sid = data.get("id")
            if not is_safe_session_id(sid):
                continue
            cwd = _strip_win_prefix(data.get("cwd"))
            out[sid] = {
                "id": sid,
                "norm_path": _norm_dir(cwd),
                "cwd": cwd,
                "rollout_path": _strip_win_prefix(data.get("rollout_path")),
                "name": str(data.get("title") or data.get("name") or ""),
                "first_user_message": str(data.get("first_user_message") or ""),
                "tokens_used": data.get("tokens_used") or 0,
                "created_at_ms": int(data.get("created_at_ms") or _to_ms(data.get("created_at")) or 0),
                "updated_at_ms": int(data.get("updated_at_ms") or _to_ms(data.get("updated_at")) or 0),
            }
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return out


def _iter_rollout_files(codex_home: Optional[Path] = None) -> List[Path]:
    root = _home(codex_home) / "sessions"
    try:
        if not root.is_dir():
            return []
        files = list(root.rglob("rollout-*.jsonl"))
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files
    except OSError:
        return []


def _rollout_meta(path: Path) -> Dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for _ in range(20):
                line = handle.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("type") == "session_meta":
                    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                    return payload
    except OSError:
        pass
    return {}


def _all_entries(codex_home: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    entries = _iter_threads(codex_home)
    # 兜底：旧版或索引库缺失时从 rollout 首行 session_meta 补齐
    if not entries:
        for path in _iter_rollout_files(codex_home)[:500]:
            meta = _rollout_meta(path)
            sid = meta.get("id") or meta.get("session_id")
            cwd = meta.get("cwd")
            if is_safe_session_id(sid) and sid not in entries and isinstance(cwd, str) and cwd:
                entries[sid] = {
                    "id": sid,
                    "norm_path": _norm_dir(cwd),
                    "cwd": cwd,
                    "rollout_path": str(path),
                    "name": "",
                    "first_user_message": "",
                    "tokens_used": 0,
                    "created_at_ms": _to_ms(meta.get("timestamp")),
                    "updated_at_ms": _to_ms(meta.get("timestamp")),
                }
    return entries


def session_ids_for_workspace(norm_path: str, codex_home: Optional[Path] = None) -> Set[str]:
    key = _norm_dir(norm_path)
    if not key:
        return set()
    return {sid for sid, entry in _all_entries(codex_home).items() if entry["norm_path"] == key}


def _clean_user_text(text: Any) -> str:
    raw = str(text or "")
    if not raw.strip():
        return ""
    cleaned = _WRAPPER_TAG_RE.sub(" ", raw)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return ""
    if cleaned.startswith("# AGENTS.md instructions"):
        return ""
    if cleaned.startswith("<"):
        return ""
    return cleaned


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts = []
    for item in content:
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict) and item.get("type") in ("input_text", "output_text", "text"):
            if item.get("text"):
                texts.append(str(item["text"]))
    return "\n".join(t for t in texts if t).strip()


def _extract_user_text_from_obj(obj: Dict[str, Any]) -> str:
    t = obj.get("type")
    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
    if t == "event_msg" and payload.get("type") == "user_message":
        return _clean_user_text(payload.get("message"))
    if t == "event_msg" and payload.get("type") == "item_completed":
        item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
        if str(item.get("type") or "").lower() in ("usermessage", "user_message"):
            return _clean_user_text(item.get("text") or _content_text(item.get("content")))
    if t == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
        return _clean_user_text(_content_text(payload.get("content")))
    return ""


def _rollout_user_texts(path: Path, limit: int = 8) -> List[str]:
    out: List[str] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line_no, line in enumerate(handle):
                if line_no >= 20000 or len(out) >= limit:
                    break
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                text = _extract_user_text_from_obj(obj)
                if text:
                    out.append(text)
    except OSError:
        pass
    return out


def first_user_message(entry: Dict[str, Any], codex_home: Optional[Path] = None) -> Optional[str]:
    direct = _clean_user_text(entry.get("first_user_message"))
    if direct:
        return direct
    path = _locate_rollout(entry, codex_home)
    if path is None:
        return None
    texts = _rollout_user_texts(path, limit=3)
    return texts[0] if texts else None


def find_matching_session(
    before_ids: Set[str],
    norm_path: str,
    prompt: str,
    codex_home: Optional[Path] = None,
) -> Optional[str]:
    if not str(prompt or "").strip():
        return None
    key = _norm_dir(norm_path)
    if not key:
        return None
    candidates = [
        entry for entry in _all_entries(codex_home).values()
        if entry["norm_path"] == key and entry["id"] not in before_ids
    ]
    candidates.sort(key=lambda item: (item["created_at_ms"], item["id"]))
    for entry in candidates:
        candidates_text = []
        direct = _clean_user_text(entry.get("first_user_message"))
        if direct:
            candidates_text.append(direct)
        # first_user_message 可能滞后或不完整时，再看 rollout 前几条用户消息
        path = _locate_rollout(entry, codex_home)
        if path is not None:
            candidates_text.extend(_rollout_user_texts(path, limit=5))
        for text in candidates_text:
            if prompt_matches(text, prompt):
                return entry["id"]
    return None


def _locate_rollout(entry: Optional[Dict[str, Any]], codex_home: Optional[Path], session_id: str = "") -> Optional[Path]:
    sid = session_id or (entry or {}).get("id") or ""
    if entry and entry.get("rollout_path"):
        path = Path(_strip_win_prefix(entry["rollout_path"]))
        try:
            if path.is_file():
                return path
        except OSError:
            pass
    if not is_safe_session_id(sid):
        return None
    root = _home(codex_home) / "sessions"
    try:
        if root.is_dir():
            hits = sorted(root.glob(f"**/rollout-*{sid}.jsonl"))
            return hits[0] if hits else None
    except OSError:
        pass
    return None


def _tool_summary(arguments: Any) -> str:
    data = arguments
    if isinstance(arguments, str):
        stripped = arguments.strip()
        try:
            data = json.loads(stripped)
        except ValueError:
            return " ".join(stripped.split())[:160]
    if isinstance(data, dict):
        for key in ("cmd", "command", "file_path", "path", "query", "pattern"):
            value = data.get(key)
            if isinstance(value, list):
                return " ".join(str(x) for x in value)[:160]
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:160]
        try:
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:160]
        except (TypeError, ValueError):
            return ""
    if isinstance(data, list):
        return " ".join(str(x) for x in data)[:160]
    return str(arguments or "")[:160]


def _parse_todos_from_plan(raw_plan: Any) -> Optional[List[Dict[str, str]]]:
    if not isinstance(raw_plan, list):
        return None
    todos = []
    for item in raw_plan[:50]:
        if not isinstance(item, dict):
            continue
        content = item.get("step") or item.get("content") or item.get("title") or ""
        status = str(item.get("status") or "")
        todos.append({"content": str(content)[:200], "status": status})
    return todos


def _is_pending_approval_event(kind: str) -> bool:
    return kind in (
        "exec_approval_request",
        "exec_command_approval_request",
        "apply_patch_approval_request",
        "request_user_input",
        "elicitation_request",
    )


def _approval_question(payload: Dict[str, Any]) -> str:
    for key in ("prompt", "question", "reason", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:240]
    cmd = payload.get("command")
    if isinstance(cmd, list):
        return ("执行命令：" + " ".join(str(c) for c in cmd))[:240]
    if isinstance(cmd, str) and cmd.strip():
        return ("执行命令：" + " ".join(cmd.split()))[:240]
    return "工具调用需要人工确认（点「打开终端」处理）"


def read_progress(session_id: str, codex_home: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    if not is_safe_session_id(session_id):
        return None
    entries = _iter_threads(codex_home)
    entry = entries.get(session_id)
    path = _locate_rollout(entry, codex_home, session_id)
    if path is None or not path.is_file():
        return None

    usage = {"prompt": 0, "completion": 0, "cached": 0}
    turn = 0
    started_turn_ids = set()
    open_tools: Dict[str, Dict[str, str]] = {}
    last_tool: Optional[Dict[str, str]] = None
    last_assistant = ""
    todos: List[Dict[str, str]] = []
    pending_question = ""
    tool_error_count = 0
    open_turn = False
    interrupted = False
    saw_event = False
    real_user_count = 0
    updated_at_ms = entry.get("updated_at_ms", 0) if entry else 0

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue  # 正在追加的半截行
                if not isinstance(obj, dict):
                    continue
                t = obj.get("type")
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                ts_ms = _to_ms(obj.get("timestamp"))
                if ts_ms:
                    updated_at_ms = max(updated_at_ms, ts_ms)

                if t == "session_meta":
                    saw_event = True
                    continue
                if t == "turn_context":
                    saw_event = True
                    continue
                if t == "response_item":
                    ptype = payload.get("type")
                    if ptype == "message":
                        role = payload.get("role")
                        text = _content_text(payload.get("content"))
                        if role == "user":
                            cleaned = _clean_user_text(text)
                            if cleaned:
                                saw_event = True
                                real_user_count += 1
                                pending_question = ""
                        elif role == "assistant" and text.strip():
                            saw_event = True
                            last_assistant = text.strip()[:400]
                    elif ptype in ("function_call", "custom_tool_call", "local_shell_call"):
                        saw_event = True
                        name = str(payload.get("name") or ("shell" if ptype == "local_shell_call" else ""))[:60]
                        args = payload.get("arguments")
                        if args is None:
                            args = payload.get("input") if payload.get("input") is not None else payload.get("action")
                        summary = _tool_summary(args)
                        info = {"name": name, "summary": summary}
                        last_tool = info
                        key = str(payload.get("call_id") or payload.get("id") or f"call_{len(open_tools)}_{turn}")
                        open_tools[key] = info
                        if name in ("update_plan", "todo_write", "todo") and isinstance(args, (str, dict)):
                            plan_data = args
                            if isinstance(args, str):
                                try:
                                    plan_data = json.loads(args)
                                except ValueError:
                                    plan_data = {}
                            if isinstance(plan_data, dict):
                                parsed = _parse_todos_from_plan(plan_data.get("plan") or plan_data.get("todos"))
                                if parsed is not None:
                                    todos = parsed
                    elif ptype in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
                        call_id = payload.get("call_id") or payload.get("id")
                        if call_id is not None:
                            open_tools.pop(str(call_id), None)
                        if payload.get("is_error"):
                            tool_error_count += 1
                    continue

                if t != "event_msg":
                    continue
                saw_event = True
                kind = payload.get("type")
                if kind == "task_started":
                    tid = payload.get("turn_id")
                    if tid:
                        started_turn_ids.add(str(tid))
                        turn = max(turn, len(started_turn_ids))
                    else:
                        turn += 1
                    open_turn = True
                    interrupted = False
                    pending_question = ""
                    open_tools.clear()
                elif kind == "user_message":
                    if str(payload.get("message") or "").strip():
                        real_user_count += 1
                    pending_question = ""
                elif kind in ("agent_message",):
                    text = str(payload.get("message") or "").strip()
                    if text:
                        last_assistant = text[:400]
                elif kind == "item_completed":
                    item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
                    itype = str(item.get("type") or "").lower()
                    if itype in ("agentmessage", "agent_message", "assistantmessage"):
                        text = str(item.get("text") or _content_text(item.get("content")) or "").strip()
                        if text:
                            last_assistant = text[:400]
                    elif itype in ("plan", "todolist", "todo_list"):
                        parsed = _parse_todos_from_plan(item.get("plan") or item.get("items") or item.get("todos"))
                        if parsed is not None:
                            todos = parsed
                elif kind == "token_count":
                    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                    tot = info.get("total_token_usage") or info.get("last_token_usage")
                    if isinstance(tot, dict):
                        usage["prompt"] = int(tot.get("input_tokens") or 0)
                        usage["completion"] = int(tot.get("output_tokens") or 0)
                        usage["cached"] = int(tot.get("cached_input_tokens") or 0)
                elif _is_pending_approval_event(str(kind or "")):
                    pending_question = _approval_question(payload)
                elif kind in ("task_complete", "turn_complete"):
                    open_turn = False
                    pending_question = ""
                    open_tools.clear()
                    last_msg = payload.get("last_agent_message")
                    if isinstance(last_msg, str) and last_msg.strip():
                        last_assistant = last_msg.strip()[:400]
                    err = payload.get("error")
                    if isinstance(err, dict) and err.get("message"):
                        interrupted = True
                elif kind in ("turn_aborted", "task_aborted"):
                    open_turn = False
                    interrupted = True
                    pending_question = ""
                    open_tools.clear()
                elif kind == "plan_update":
                    parsed = _parse_todos_from_plan(payload.get("plan"))
                    if parsed is not None:
                        todos = parsed
    except OSError:
        pass

    turn = max(turn, real_user_count)
    if usage["prompt"] == 0 and entry and entry.get("tokens_used"):
        try:
            usage["prompt"] = int(entry["tokens_used"])
        except (TypeError, ValueError):
            pass

    todo_done = sum(1 for item in todos if item["status"] == "completed")
    if pending_question:
        phase, phase_label = "waiting_approval", "等待审批"
    elif open_tools:
        phase, phase_label = "running_tool", "执行工具中"
        last_tool = next(reversed(list(open_tools.values())), last_tool)
    elif open_turn:
        phase, phase_label = "thinking", "思考与生成中"
    elif saw_event:
        phase = "turn_done"
        phase_label = "已中断" if interrupted else "本轮已结束"
    else:
        phase, phase_label = "starting", "会话初始化"

    return {
        "session_id": session_id,
        "name": (entry.get("name") or "") if entry else "",
        "updated_at_ms": updated_at_ms,
        "turn": turn,
        "phase": phase,
        "phase_label": phase_label,
        "pending_question": pending_question,
        "todos": todos,
        "todo_total": len(todos),
        "todo_done": todo_done,
        "usage": usage,
        "last_tool": last_tool,
        "last_assistant": last_assistant,
        "tool_error_count": tool_error_count,
    }
