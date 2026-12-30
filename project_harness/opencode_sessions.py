#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读对接 OpenCode 本地会话库（默认 ~/.local/share/opencode/opencode.db）。

只服务「由 project-harness 启动的 opencode 任务」：
- 启动前快照某工作区已有的会话 ID，启动后按「新出现的会话 ID + 首条用户消息匹配 prompt」认领；
- 认领成功后按会话 ID（ses_...）只读汇总消息、工具分片、TODO 与 token 用量。

兼容 OpenCode 并存的两套表结构（实测于 OpenCode 2.6.x）：
- v2：session_v2 + session_message（type 为 user / assistant / idle 等）+ session_part（type 为 tool / text / reasoning）；
- 旧版 v1：session + message（data.role）+ part（data.type）+ todo。
注意：OpenCode 的 permission 表存的是「权限规则配置」，不是待审批请求，不能拿它判断等待审批。

所有连接一律以 SQLite mode=ro 只读 URI 打开，绝不写库、不建表、不碰 auth.json 等凭据文件。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .atomcode_sessions import prompt_matches

# OpenCode 会话 ID 形如 ses_d546e6247ffekyOUqJpfHYWztu（前缀固定，后接字母数字）
_SESSION_ID_RE = re.compile(r"^ses_[0-9A-Za-z]{6,64}$")


def default_db_path() -> Path:
    override = os.environ.get("OPENCODE_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    data_home = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(data_home).expanduser() if data_home else Path.home() / ".local" / "share"
    return base / "opencode" / "opencode.db"


def is_safe_session_id(value: Any) -> bool:
    return bool(isinstance(value, str) and _SESSION_ID_RE.match(value))


def _db_path(db_path: Optional[Path]) -> Path:
    return Path(db_path).expanduser() if db_path is not None else default_db_path()


def _norm_dir(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("\\\\?\\"):
        text = text[4:]
    text = text.replace("/", os.sep).replace("\\", os.sep)
    if not text:
        return ""
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))


def _connect(db_path: Optional[Path]) -> Optional[sqlite3.Connection]:
    path = _db_path(db_path)
    try:
        if not path.is_file():
            return None
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=0.5)
        con.row_factory = sqlite3.Row
        return con
    except (OSError, sqlite3.Error):
        return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return {}


def _session_entry_from_row(row: sqlite3.Row, is_v2: bool) -> Optional[Dict[str, Any]]:
    data = dict(row)
    sid = data.get("id")
    directory = data.get("directory")
    if not is_safe_session_id(sid) or not isinstance(directory, str) or not directory.strip():
        return None
    return {
        "id": sid,
        "norm_path": _norm_dir(directory),
        "name": str(data.get("title") or ""),
        "created_at_ms": _int(data.get("time_created")),
        "updated_at_ms": _int(data.get("time_updated")),
        "v2": is_v2,
    }


def _fetch_session_row(con: sqlite3.Connection, session_id: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    try:
        row = con.execute("SELECT * FROM session_v2 WHERE id = ?", (session_id,)).fetchone()
        if row is not None:
            return dict(row), True
    except sqlite3.Error:
        pass
    try:
        row = con.execute("SELECT * FROM session WHERE id = ?", (session_id,)).fetchone()
        if row is not None:
            return dict(row), False
    except sqlite3.Error:
        pass
    return None, False


def _iter_sessions(db_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """只取顶层会话（parent_id 为空的；子代理会话不算独立工单任务）。"""
    con = _connect(db_path)
    if con is None:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    try:
        try:
            rows = con.execute("SELECT * FROM session_v2").fetchall()
            for row in rows:
                raw = dict(row)
                if raw.get("parent_id"):
                    continue
                entry = _session_entry_from_row(row, True)
                if entry is not None:
                    out[entry["id"]] = entry
        except sqlite3.Error:
            pass
        try:
            rows = con.execute("SELECT * FROM session").fetchall()
            for row in rows:
                raw = dict(row)
                if raw.get("parent_id"):
                    continue
                entry = _session_entry_from_row(row, False)
                if entry is not None and entry["id"] not in out:
                    out[entry["id"]] = entry
        except sqlite3.Error:
            pass
    finally:
        con.close()
    return out


def _first_user_message_v2(con: sqlite3.Connection, session_id: str) -> Optional[str]:
    try:
        rows = con.execute(
            "SELECT id, data FROM session_message WHERE session_id = ? AND type = 'user' "
            "ORDER BY time_created ASC, CAST(seq AS INTEGER) ASC LIMIT 5",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        data = _json_obj(row["data"])
        text = data.get("text")
        if isinstance(text, str) and text.strip():
            return text
        # 兜底：用户正文拆在 session_part 里
        try:
            parts = con.execute(
                "SELECT data FROM session_part WHERE message_id = ? AND type = 'text' "
                "ORDER BY ordinal ASC",
                (row["id"],),
            ).fetchall()
            joined = "\n".join(
                str(p.get("text") or "") for p in (_json_obj(p_row["data"]) for p_row in parts)
                if str(p.get("text") or "").strip()
            ).strip()
            if joined:
                return joined
        except sqlite3.Error:
            continue
    return None


def _first_user_message_v1(con: sqlite3.Connection, session_id: str) -> Optional[str]:
    try:
        rows = con.execute(
            "SELECT id, data FROM message WHERE session_id = ? "
            "ORDER BY time_created ASC LIMIT 20",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        data = _json_obj(row["data"])
        if data.get("role") != "user":
            continue
        try:
            parts = con.execute(
                "SELECT data FROM part WHERE message_id = ? ORDER BY time_created ASC",
                (row["id"],),
            ).fetchall()
        except sqlite3.Error:
            return None
        texts = []
        for p_row in parts:
            p = _json_obj(p_row["data"])
            if p.get("type") == "text" and str(p.get("text") or "").strip():
                texts.append(str(p["text"]))
        if texts:
            return "\n".join(texts)
        text = data.get("text")
        if isinstance(text, str) and text.strip():
            return text
    return None


def first_user_message(session_id: str, db_path: Optional[Path] = None) -> Optional[str]:
    con = _connect(db_path)
    if con is None:
        return None
    try:
        _, is_v2 = _fetch_session_row(con, session_id)
        if is_v2:
            return _first_user_message_v2(con, session_id)
        return _first_user_message_v1(con, session_id)
    finally:
        con.close()


def session_ids_for_workspace(norm_path: str, db_path: Optional[Path] = None) -> Set[str]:
    key = _norm_dir(norm_path)
    if not key:
        return set()
    return {sid for sid, entry in _iter_sessions(db_path).items() if entry["norm_path"] == key}


def find_matching_session(
    before_ids: Set[str],
    norm_path: str,
    prompt: str,
    db_path: Optional[Path] = None,
) -> Optional[str]:
    """在 before_ids 之外、同工作目录下找首条用户消息与 prompt 匹配的顶层新会话。"""
    if not str(prompt or "").strip():
        return None
    key = _norm_dir(norm_path)
    if not key:
        return None
    candidates = [
        entry for entry in _iter_sessions(db_path).values()
        if entry["norm_path"] == key and entry["id"] not in before_ids
    ]
    candidates.sort(key=lambda item: (item["created_at_ms"], item["id"]))

    con = _connect(db_path)
    if con is None:
        return None
    try:
        for entry in candidates:
            text = (
                _first_user_message_v2(con, entry["id"])
                if entry["v2"]
                else _first_user_message_v1(con, entry["id"])
            )
            if text is None:
                continue  # 会话刚建、首条用户消息还没落库
            if prompt_matches(text, prompt):
                return entry["id"]
    finally:
        con.close()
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
        for key in ("filePath", "file_path", "path", "command", "pattern", "query", "url"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:160]
        try:
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:160]
        except (TypeError, ValueError):
            return ""
    if isinstance(data, list):
        return " ".join(str(part) for part in data)[:160]
    return str(arguments or "")[:160]


def _usage_from_tokens(tokens: Any) -> Dict[str, int]:
    data = tokens if isinstance(tokens, dict) else {}
    cache = data.get("cache") if isinstance(data.get("cache"), dict) else {}
    return {
        "prompt": _int(data.get("input")),
        "completion": _int(data.get("output")),
        "cached": _int(cache.get("read")),
    }


def _read_todos(con: sqlite3.Connection, session_id: str) -> List[Dict[str, str]]:
    rows = []
    try:
        rows = con.execute(
            "SELECT content, status FROM todo WHERE session_id = ? ORDER BY position ASC",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        try:
            rows = con.execute(
                "SELECT content, status FROM todo WHERE session_id = ? ORDER BY time_created ASC",
                (session_id,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
    todos: List[Dict[str, str]] = []
    for row in rows[:50]:
        todos.append({
            "content": str(row["content"] or "")[:200],
            "status": str(row["status"] or ""),
        })
    return todos


def _progress_v2(con: sqlite3.Connection, sid: str, session_row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        msg_rows = con.execute(
            "SELECT id, type, time_created, data FROM session_message "
            "WHERE session_id = ? ORDER BY time_created ASC, CAST(seq AS INTEGER) ASC",
            (sid,),
        ).fetchall()
    except sqlite3.Error:
        msg_rows = []
    try:
        part_rows = con.execute(
            "SELECT message_id, type, ordinal, time_created, data FROM session_part "
            "WHERE session_id = ?",
            (sid,),
        ).fetchall()
    except sqlite3.Error:
        part_rows = []

    msg_type_by_id: Dict[str, str] = {}
    usage = {"prompt": 0, "completion": 0, "cached": 0}
    turn = 0
    last_msg_type = ""
    last_assistant_data: Dict[str, Any] = {}
    last_assistant_completed = False

    for row in msg_rows:
        mtype = str(row["type"] or "")
        data = _json_obj(row["data"])
        msg_type_by_id[str(row["id"])] = mtype
        last_msg_type = mtype
        if mtype == "user":
            turn += 1
        elif mtype == "assistant":
            u = _usage_from_tokens(data.get("tokens"))
            for k in ("prompt", "completion", "cached"):
                usage[k] += u[k]
            last_assistant_data = data
            t = data.get("time") if isinstance(data.get("time"), dict) else {}
            last_assistant_completed = bool(t.get("completed")) or bool(data.get("finish"))

    # 个别版本 assistant token 记在 session_v2 列里时兜底
    if usage["prompt"] == 0 and session_row.get("tokens_input"):
        usage = {
            "prompt": _int(session_row.get("tokens_input")),
            "completion": _int(session_row.get("tokens_output")),
            "cached": _int(session_row.get("tokens_cache_read")),
        }

    # session_part 主键是 (message_id, ordinal)，跨消息按 time_created + ordinal 排
    parts: List[Tuple[int, int, Dict[str, Any], str]] = []
    for row in part_rows:
        ordinal = _int(row["ordinal"])
        parts.append((int(row["time_created"] or 0), ordinal, _json_obj(row["data"]), str(row["message_id"])))
    parts.sort(key=lambda item: (item[0], item[1]))

    open_tools: Dict[str, Dict[str, str]] = {}
    last_tool: Optional[Dict[str, str]] = None
    last_assistant = str(last_assistant_data.get("text") or "")[:400]
    tool_error_count = 0

    for _, _, part, mid in parts:
        ptype = part.get("type")
        if ptype == "tool":
            name = str(part.get("name") or part.get("tool") or "")[:60]
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            status = str(state.get("status") or "")
            info = {"name": name, "summary": _tool_summary(state.get("input"))}
            last_tool = info
            key = str(part.get("callID") or part.get("id") or f"call_{len(open_tools)}")
            if status in ("pending", "running"):
                open_tools[key] = info
            elif status in ("completed", "error"):
                open_tools.pop(key, None)
                if status == "error":
                    tool_error_count += 1
        elif ptype == "text" and msg_type_by_id.get(mid) == "assistant":
            text = str(part.get("text") or "").strip()
            if text:
                last_assistant = text[:400]

    idle_outcome = str(session_row.get("idle_outcome") or "")
    is_idle = last_msg_type == "idle" or bool(
        last_assistant_completed
        and last_assistant_data.get("finish") in ("stop", "end_turn", "length")
        and not open_tools
    )

    if not msg_rows and turn == 0:
        phase, phase_label = "starting", "会话初始化"
    elif is_idle:
        phase = "turn_done"
        phase_label = "已中断" if idle_outcome == "interrupted" else "本轮已结束"
    elif open_tools:
        phase, phase_label = "running_tool", "执行工具中"
        # 优先展示还在执行的那个工具
        last_tool = next(reversed(list(open_tools.values())), last_tool)
    else:
        phase, phase_label = "thinking", "思考与生成中"

    return _build_result(sid, session_row, turn, phase, phase_label, "", _read_todos(con, sid), usage, last_tool, last_assistant, tool_error_count)


def _progress_v1(con: sqlite3.Connection, sid: str, session_row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        msg_rows = con.execute(
            "SELECT id, data FROM message WHERE session_id = ? ORDER BY time_created ASC",
            (sid,),
        ).fetchall()
    except sqlite3.Error:
        msg_rows = []
    try:
        part_rows = con.execute(
            "SELECT message_id, data FROM part WHERE session_id = ? ORDER BY time_created ASC",
            (sid,),
        ).fetchall()
    except sqlite3.Error:
        part_rows = []

    role_by_id: Dict[str, str] = {}
    user_msg_ids = set()
    assistant_msg_ids = set()
    last_msg_role = ""
    last_assistant_completed = False
    for row in msg_rows:
        mid = str(row["id"])
        data = _json_obj(row["data"])
        role = str(data.get("role") or "")
        role_by_id[mid] = role
        last_msg_role = role
        if role == "user":
            user_msg_ids.add(mid)
        elif role == "assistant":
            assistant_msg_ids.add(mid)
            t = data.get("time") if isinstance(data.get("time"), dict) else {}
            last_assistant_completed = bool(t.get("completed")) or bool(data.get("finish"))

    open_tools: Dict[str, Dict[str, str]] = {}
    last_tool: Optional[Dict[str, str]] = None
    last_assistant = ""
    step_finish_stop = False
    for row in part_rows:
        part = _json_obj(row["data"])
        mid = str(row["message_id"])
        ptype = part.get("type")
        if ptype == "tool":
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            status = str(state.get("status") or "")
            info = {
                "name": str(part.get("tool") or part.get("name") or "")[:60],
                "summary": _tool_summary(state.get("input")),
            }
            last_tool = info
            key = str(part.get("callID") or part.get("id") or f"call_{len(open_tools)}")
            if status in ("pending", "running"):
                open_tools[key] = info
            elif status in ("completed", "error"):
                open_tools.pop(key, None)
        elif ptype == "text" and mid in assistant_msg_ids:
            text = str(part.get("text") or "").strip()
            if text:
                last_assistant = text[:400]
        elif ptype == "step-finish":
            step_finish_stop = part.get("reason") in ("stop", "end_turn")

    todos = _read_todos(con, sid)
    turn = len(user_msg_ids)
    # v1 会话 token 优先用 session 汇总列
    usage = {
        "prompt": _int(session_row.get("tokens_input")),
        "completion": _int(session_row.get("tokens_output")),
        "cached": _int(session_row.get("tokens_cache_read")),
    }
    is_idle = (last_msg_role == "assistant" and last_assistant_completed and not open_tools) or (
        step_finish_stop and not open_tools and last_msg_role == "assistant"
    )
    if not msg_rows and turn == 0:
        phase, phase_label = "starting", "会话初始化"
    elif is_idle:
        phase, phase_label = "turn_done", "本轮已结束"
    elif open_tools:
        phase, phase_label = "running_tool", "执行工具中"
    else:
        phase, phase_label = "thinking", "思考与生成中"

    return _build_result(sid, session_row, turn, phase, phase_label, "", todos, usage, last_tool, last_assistant, 0)


def _build_result(
    sid: str,
    session_row: Dict[str, Any],
    turn: int,
    phase: str,
    phase_label: str,
    pending_question: str,
    todos: List[Dict[str, str]],
    usage: Dict[str, int],
    last_tool: Optional[Dict[str, str]],
    last_assistant: str,
    tool_error_count: int,
) -> Dict[str, Any]:
    todo_done = sum(1 for item in todos if item["status"] == "completed")
    return {
        "session_id": sid,
        "name": str(session_row.get("title") or ""),
        "updated_at_ms": _int(session_row.get("time_updated")),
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


def read_progress(session_id: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """按 OpenCode 会话 ID（ses_...）汇总一次进度快照；找不到会话返回 None。"""
    if not is_safe_session_id(session_id):
        return None
    con = _connect(db_path)
    if con is None:
        return None
    try:
        row, is_v2 = _fetch_session_row(con, session_id)
        if row is None:
            return None
        if is_v2:
            return _progress_v2(con, session_id, row)
        return _progress_v1(con, session_id, row)
    except sqlite3.Error:
        return None
    finally:
        con.close()
