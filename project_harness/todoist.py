# -*- coding: utf-8 -*-
"""Todoist 接入：把工单推到 Todoist 的任务（REST v2 + 个人 API token）。

只做**单向**：本应用是工单的源头，Todoist 那边是给你在手机上看、顺手打勾的副本。

- 推过的工单记着 Todoist 任务 id，再推就更新那一条；没推过才新建，避免重复堆任务
- 工单完成 / 取消 → 关掉任务；重新打开 → 恢复任务
- 网络、权限、限流这些错误都转成 TodoistError，`kind` 让前端给不同提示

不依赖任何第三方库：标准库 urllib 足够，也免得多一份装包步骤。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

API = "https://api.todoist.com/rest/v2"
TIMEOUT = 20
# 工单优先级 → Todoist 优先级（4 最紧急，1 普通）
PRIORITY = {"high": 4, "medium": 3, "low": 1}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLOSED_STATUSES = ("done", "cancelled")


class TodoistError(Exception):
    """可预期的调接口失败。kind: token / network / limit / api，status 是 HTTP 状态码。"""

    def __init__(self, message: str, kind: str = "api", status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def _http_error(exc: urllib.error.HTTPError) -> TodoistError:
    detail = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
        detail = (json.loads(raw).get("error") or raw).strip() if raw else ""
    except Exception:  # noqa: BLE001 - 错误体解析失败不影响判断状态码
        detail = ""
    status = int(getattr(exc, "code", 0) or 0)
    if status in (401, 403):
        return TodoistError("Todoist 不认这个 token：去设置里核对一下，或者重新生成一个", kind="token", status=status)
    if status == 404:
        return TodoistError("Todoist 那边找不到这个任务或项目（可能被删了）", kind="api", status=status)
    if status == 429:
        return TodoistError("Todoist 限流了，等几十秒再试", kind="limit", status=status)
    return TodoistError(f"Todoist 返回 {status}{('：' + detail) if detail else ''}", kind="api", status=status)


def request(token: str, method: str, path: str, payload: Optional[dict] = None,
            timeout: int = TIMEOUT) -> Any:
    """发一次请求；204 返回 None。所有失败都转成 TodoistError。"""
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"{API}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TodoistError(f"连不上 Todoist：{exc}", kind="network") from None
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        return None


def _rows(data: Any) -> List[dict]:
    """v2 直接给数组；以后换成分页结构（{"results": [...]}）也照样能读。"""
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return [row for row in data["results"] if isinstance(row, dict)]
    return []


def projects(token: str, timeout: int = TIMEOUT) -> List[Dict[str, str]]:
    """能看见的项目列表：既用来验证 token，也给设置页的下拉框用。"""
    data = request(token, "GET", "/projects", timeout=timeout)
    return [
        {"id": str(row.get("id") or ""), "name": str(row.get("name") or "")}
        for row in _rows(data)
    ]


def task_payload(project, item) -> Dict[str, Any]:
    """把一条工单翻成 Todoist 任务字段：标题带编号，描述里放正文与完成标准。"""
    lines = [f"{project.name} · {item.type_name or item.type}"]
    description = (item.description or "").strip()
    if description:
        lines += ["", description]
    outcome = (item.outcome or "").strip()
    if outcome:
        extra_title = item.item_type.extra if item.item_type else "完成标准"
        lines += ["", f"## {extra_title}"]
        lines += [f"- {line.strip()}" for line in outcome.splitlines() if line.strip()]
    payload: Dict[str, Any] = {
        "content": f"{item.ref} {item.title}".strip()[:300],
        "description": "\n".join(lines)[:4000],
        "priority": PRIORITY.get(item.priority, 3),
    }
    if _DATE.match((item.end_at or "").strip()):
        payload["due_date"] = item.end_at.strip()
    return payload


def create_task(token: str, payload: dict, timeout: int = TIMEOUT) -> Dict[str, Any]:
    data = request(token, "POST", "/tasks", payload, timeout=timeout)
    return data if isinstance(data, dict) else {}


def update_task(token: str, task_id: str, payload: dict, timeout: int = TIMEOUT) -> None:
    request(token, "POST", f"/tasks/{task_id}", payload, timeout=timeout)


def close_task(token: str, task_id: str, timeout: int = TIMEOUT) -> None:
    request(token, "POST", f"/tasks/{task_id}/close", timeout=timeout)


def reopen_task(token: str, task_id: str, timeout: int = TIMEOUT) -> None:
    request(token, "POST", f"/tasks/{task_id}/reopen", timeout=timeout)
