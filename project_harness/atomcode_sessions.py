#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读对接 AtomCode 本地会话目录（默认 ~/.atomcode/sessions）。

只服务「由 project-harness 启动的 atomcode 任务」：
- 启动前快照某工作区已有的会话 ID，启动后按「新出现的 ID + 首条 user_message 匹配 prompt」认领；
- 认领成功后按 session_id 只读汇总 .events / .todos 的进度摘要（工具动作、审批等待、TODO、token）。

不做的事：不写 AtomCode 的任何文件、不碰 auth.toml / config.toml、不导入用户手动开启的会话。
兼容本机并存的新格式（.index + .events，format 15）与旧格式（.meta + .jsonl）。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

# 会话 ID 只允许标准 UUID 形态，防止拼路径时越出会话目录
_SESSION_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# 找首条 user_message 时最多扫的行数（提示词在会话开头，异常大文件也不死循环）
_FIRST_MSG_MAX_LINES = 5000
# 兼容秒级 / 毫秒级时间戳的分界（约 2001-09 之后的秒级时间戳都小于它）
_MS_THRESHOLD = 10_000_000_000


def default_sessions_dir() -> Path:
    override = os.environ.get("ATOMCODE_SESSIONS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".atomcode" / "sessions"


def _root(sessions_dir: Optional[Path]) -> Path:
    return Path(sessions_dir).expanduser() if sessions_dir is not None else default_sessions_dir()


def is_safe_session_id(value: Any) -> bool:
    return bool(isinstance(value, str) and _SESSION_ID_RE.match(value))


def _norm_dir(value: Any) -> str:
    """与 storage.normalize_workspace_path 同规则，但不反向 import storage。"""
    text = str(value or "").strip().replace("/", os.sep).replace("\\", os.sep)
    if not text:
        return ""
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))


def _to_ms(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number * 1000 if 0 < number < _MS_THRESHOLD else max(0, number)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _iter_meta_entries(sessions_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """读取 .meta / .index 元信息，按会话 id 去重（同 id 时以较新的 .index 为准）。"""
    root = _root(sessions_dir)
    entries: Dict[str, Dict[str, Any]] = {}
    try:
        if not root.is_dir():
            return entries
        paths = sorted(root.glob("*/*.meta")) + sorted(root.glob("*/*.index"))
    except OSError:
        return entries
    for path in paths:
        data = _read_json(path)
        if not data:
            continue
        session_id = data.get("id")
        working_dir = data.get("working_dir")
        if not is_safe_session_id(session_id) or not isinstance(working_dir, str) or not working_dir.strip():
            continue
        entries[session_id] = {
            "id": session_id,
            "working_dir": working_dir,
            "norm_path": _norm_dir(working_dir),
            "name": str(data.get("name") or ""),
            "created_at_ms": _to_ms(data.get("created_at")),
            "updated_at_ms": _to_ms(data.get("updated_at")),
            "turn_count": int(data.get("turn_count") or 0) if str(data.get("turn_count") or 0).isdigit() else 0,
            "dir": path.parent,
        }
    return entries


def session_ids_for_workspace(norm_path: str, sessions_dir: Optional[Path] = None) -> Set[str]:
    """返回指定工作目录下当前已存在的全部 AtomCode 会话 ID（用于启动前快照）。"""
    key = _norm_dir(norm_path)
    if not key:
        return set()
    return {sid for sid, entry in _iter_meta_entries(sessions_dir).items() if entry["norm_path"] == key}


def _event_dict(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    event = row.get("event")
    if isinstance(event, str):
        try:
            event = json.loads(event)
        except ValueError:
            return None
    return event if isinstance(event, dict) else None


def first_user_message(entry: Dict[str, Any]) -> Optional[str]:
    """取会话首条用户消息文本；还没落盘返回 None。兼容 .events 与旧 .jsonl。"""
    session_id = entry["id"]
    folder: Path = entry["dir"]
    events_path = folder / f"{session_id}.events"
    if events_path.is_file():
        try:
            with events_path.open("r", encoding="utf-8", errors="replace") as handle:
                for index, line in enumerate(handle):
                    if index >= _FIRST_MSG_MAX_LINES:
                        break
                    line = line.strip()
                    if not line or not line.startswith("{"):
                        continue  # 追加写半截的最后一行，跳过等下次
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    event = _event_dict(row)
                    if event and event.get("kind") == "user_message":
                        text = event.get("text")
                        if isinstance(text, str) and text.strip():
                            return text
                        return None
        except OSError:
            pass
    # 旧格式：每行一轮摘要，user 字段就是该轮用户输入
    jsonl_path = folder / f"{session_id}.jsonl"
    if jsonl_path.is_file():
        try:
            with jsonl_path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and isinstance(row.get("user"), str) and row["user"].strip():
                        return row["user"]
        except OSError:
            pass
    return None


def prompt_matches(user_text: str, prompt: str) -> bool:
    """首条用户输入与本次启动 prompt 对齐（忽略空白差异，允许 CLI 对长文本的首尾截断）。"""
    user_norm = " ".join(str(user_text or "").split())
    prompt_norm = " ".join(str(prompt or "").split())
    if not user_norm or not prompt_norm:
        return False
    if user_norm == prompt_norm:
        return True
    if min(len(user_norm), len(prompt_norm)) < 40:
        return False
    prefix = prompt_norm[:120]
    return user_norm.startswith(prefix) or prompt_norm.startswith(user_norm[:120])


def find_matching_session(
    before_ids: Set[str],
    norm_path: str,
    prompt: str,
    sessions_dir: Optional[Path] = None,
) -> Optional[str]:
    """在 before_ids 之外、同工作目录下找首条消息与 prompt 匹配的新会话。"""
    if not str(prompt or "").strip():
        return None
    key = _norm_dir(norm_path)
    if not key:
        return None
    candidates = [
        entry for entry in _iter_meta_entries(sessions_dir).values()
        if entry["norm_path"] == key and entry["id"] not in before_ids
    ]
    candidates.sort(key=lambda item: (item["created_at_ms"], item["id"]))
    for entry in candidates:
        text = first_user_message(entry)
        if text is None:
            continue  # 会话刚建目录、首条消息还没 flush
        if prompt_matches(text, prompt):
            return entry["id"]
    return None


def _tool_summary(arguments: Any) -> str:
    data = arguments
    if isinstance(arguments, str):
        try:
            data = json.loads(arguments)
        except ValueError:
            return arguments.strip()[:160]
    if isinstance(data, dict):
        for key in ("file_path", "path", "command", "pattern", "query", "url"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:160]
        try:
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:160]
        except (TypeError, ValueError):
            return ""
    return str(arguments or "")[:160]


def _read_todos(folder: Path, session_id: str) -> List[Dict[str, str]]:
    data = _read_json(folder / f"{session_id}.todos")
    raw = data.get("todos") if data else None
    if not isinstance(raw, list):
        return []
    todos: List[Dict[str, str]] = []
    for item in raw[:50]:
        if not isinstance(item, dict):
            continue
        todos.append({
            "content": str(item.get("content") or "")[:200],
            "status": str(item.get("status") or ""),
        })
    return todos


def read_progress(agent_session_id: str, sessions_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """按会话 UUID 汇总一次进度快照；找不到任何会话文件返回 None。所有正文都做截断。"""
    if not is_safe_session_id(agent_session_id):
        return None
    root = _root(sessions_dir)
    entry = _iter_meta_entries(root).get(agent_session_id)
    folder: Optional[Path] = entry["dir"] if entry else None
    if folder is None:
        for pattern in (f"{agent_session_id}.index", f"{agent_session_id}.meta", f"{agent_session_id}.events"):
            try:
                hit = next(root.glob(f"*/{pattern}"), None)
            except OSError:
                hit = None
            if hit is not None:
                folder = hit.parent
                break
    if folder is None or not folder.is_dir():
        return None

    usage = {"prompt": 0, "completion": 0, "cached": 0}
    max_turn = int(entry.get("turn_count") or 0) if entry else 0
    open_tools: Dict[str, Dict[str, str]] = {}
    last_tool: Optional[Dict[str, str]] = None
    last_assistant = ""
    pending_question = ""
    tool_error_count = 0
    saw_event = False
    open_turn = False
    events_path = folder / f"{agent_session_id}.events"

    if events_path.is_file():
        try:
            with events_path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue  # 正在追加的半截行
                    if not isinstance(row, dict):
                        continue
                    event = _event_dict(row)
                    if not event:
                        continue
                    kind = event.get("kind")
                    if not kind:
                        continue
                    saw_event = True
                    turn = event.get("turn")
                    if isinstance(turn, int) and turn > max_turn:
                        max_turn = turn
                    if kind == "turn_start":
                        open_turn = True
                        pending_question = ""
                    elif kind == "user_message":
                        pending_question = ""
                    elif kind == "asked":
                        question = event.get("question")
                        prompt_text = question.get("prompt") if isinstance(question, dict) else question
                        pending_question = str(prompt_text or "")[:240]
                    elif kind == "answered":
                        pending_question = ""
                    elif kind == "assistant_message":
                        text = event.get("text")
                        if isinstance(text, str) and text.strip():
                            last_assistant = text.strip()[:400]
                    elif kind == "tool_started":
                        call = event.get("call")
                        if not isinstance(call, dict):
                            call = {}
                        info = {
                            "name": str(call.get("name") or "")[:60],
                            "summary": _tool_summary(call.get("arguments")),
                        }
                        last_tool = info
                        key = str(call.get("id") or f"{info['name']}_{len(open_tools)}")
                        open_tools[key] = info
                    elif kind == "tool_result_logged":
                        call_id = event.get("call_id")
                        if call_id is not None:
                            open_tools.pop(str(call_id), None)
                        if event.get("is_error"):
                            tool_error_count += 1
                    elif kind == "usage":
                        u = event.get("usage")
                        if isinstance(u, dict):
                            for ukey in ("prompt", "completion", "cached"):
                                val = u.get(ukey)
                                if isinstance(val, (int, float)) and not isinstance(val, bool):
                                    usage[ukey] += int(val)
                    elif kind == "turn_end":
                        open_turn = False
                        pending_question = ""
                        open_tools.clear()
        except OSError:
            pass

    todos = _read_todos(folder, agent_session_id)
    todo_done = sum(1 for item in todos if item["status"] == "completed")
    if pending_question:
        phase, phase_label = "waiting_approval", "等待审批"
    elif open_tools:
        phase, phase_label = "running_tool", "执行工具中"
    elif open_turn:
        phase, phase_label = "thinking", "思考与生成中"
    elif saw_event:
        phase, phase_label = "turn_done", "本轮已结束"
    else:
        phase, phase_label = "starting", "会话初始化"

    return {
        "session_id": agent_session_id,
        "name": entry.get("name", "") if entry else "",
        "updated_at_ms": entry.get("updated_at_ms", 0) if entry else 0,
        "turn": max_turn,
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
