# -*- coding: utf-8 -*-
"""禅道（ZenTao）接入：把禅道项目下的需求 / 测试同步成本应用的工单。

只做**单向只读**：从禅道读取项目、需求、测试与详情，规范化成统一结构后交给 ``bridge``
创建工单，从不向禅道回写任何数据。

- 所有可预期的失败都转成 :class:`ZentaoError`，``kind`` 让前端给出不同提示
- 只用标准库 ``urllib`` / ``json`` / ``urllib.parse``，不引第三方依赖

接口基于禅道 REST v1，路径集中在本模块常量里，方便按禅道版本调整；不同版本返回结构
的差异都收敛在 ``_rows`` / ``_normalize_story`` / ``_normalize_test`` 内部，上层只依赖
规范化后的统一结构 ``{id, title, description, outcome}``。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

# 单次请求的超时上限（秒），与 todoist 客户端保持一致
TIMEOUT = 20

# 禅道 REST v1 的路径前缀；具体 path 由各业务方法拼接
_API = "/api.php/v1"


class ZentaoError(Exception):
    """可预期的调接口失败。

    kind 取值：``config`` / ``invalid_url`` / ``auth`` / ``network`` / ``not_found`` / ``api``，
    status 是 HTTP 状态码（无状态码时为 0）。
    """

    def __init__(self, message: str, kind: str = "api", status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def _url(base: str, path: str) -> str:
    """把服务器地址、接口前缀与具体 path 拼成完整 URL。

    地址可能只是站点根（``http://host``），也可能已经带了接口前缀（``http://host/api.php/v1``，
    环境变量里常见这种写法）；已带 ``/api.php`` 时不再重复拼接，避免出现两段前缀。
    """
    root = (base or "").rstrip("/")
    if "/api.php" in root:
        return root + path
    return root + _API + path


def _http_error(exc: urllib.error.HTTPError) -> ZentaoError:
    """把 HTTPError 按状态码分类成 ZentaoError。"""
    detail = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    detail = str(
                        parsed.get("error") or parsed.get("message") or ""
                    ).strip()
                if not detail:
                    detail = raw
            except ValueError:
                detail = raw
    except Exception:  # noqa: BLE001 - 错误体解析失败不影响状态码判断
        detail = ""
    status = int(getattr(exc, "code", 0) or 0)
    if status in (401, 403):
        return ZentaoError(
            "禅道不认这个账号或密码（或登录已失效）", kind="auth", status=status
        )
    if status == 404:
        return ZentaoError(
            "禅道那边找不到该项目或条目（可能被删了或无权限）",
            kind="not_found",
            status=status,
        )
    return ZentaoError(
        f"禅道返回 {status}{('：' + detail) if detail else ''}", kind="api", status=status
    )


def request(
    base: str,
    method: str,
    path: str,
    token: str = "",
    payload: Optional[dict] = None,
    timeout: int = TIMEOUT,
) -> Any:
    """发一次请求；204 / 空响应返回 None。所有失败都转成 ZentaoError。

    ``base`` 完全由调用方传入（来自已保存配置或环境变量），本模块不读环境变量、不碰数据库。
    """
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(_url(base, path), data=data, method=method)
    if token:
        req.add_header("Token", token)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ZentaoError(f"连不上禅道：{exc}", kind="network") from None
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        return None


def _rows(data: Any, key: str) -> List[dict]:
    """从多种返回结构里取出对象列表。

    禅道不同版本 / 不同接口可能给裸数组、``{"<key>": [...]}``、``{"data": [...]}``
    或直接一个单对象；这里统一收敛成 ``list[dict]``。
    """
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for name in (key, "data", "results", "items", "list"):
            value = data.get(name)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        if data.get("id") is not None:
            return [data]
    return []


def _first(data: Any, key: str) -> dict:
    """取单个对象：列表取第一项，字典本身可能就是对象或包了一层 key。"""
    rows = _rows(data, key)
    if rows:
        return rows[0]
    if isinstance(data, dict):
        for name in (key, "data"):
            value = data.get(name)
            if isinstance(value, dict):
                return value
        return data
    return {}


def _normalize_story(row: dict) -> Dict[str, str]:
    """禅道需求 → 统一结构：spec 是需求描述、verify 是验收标准。

    除四段正文外还带筛选用字段（priority / assigned_to / status / module /
    est_started / deadline），缺失一律补空串，禅道版本差异收敛在本层。
    """
    return {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or ""),
        "description": str(row.get("spec") or row.get("description") or ""),
        "outcome": str(row.get("verify") or ""),
        "priority": str(row.get("pri") or ""),
        "assigned_to": _account_of(row.get("assignedTo")),
        "status": str(row.get("status") or ""),
        "module": _module_of(row.get("module")),
        "est_started": _date_of(row.get("estStarted")),
        "deadline": _date_of(row.get("deadline")),
    }


def _account_of(value: Any) -> str:
    """指派人：可能是账号字符串，也可能是 {"account": "..."} 结构。"""
    if isinstance(value, dict):
        return str(value.get("account") or value.get("id") or "")
    return str(value or "")


def _module_of(value: Any) -> str:
    """所属模块：可能是 id / 名称字符串，也可能是 {"name": ..., "id": ...} 结构。"""
    if isinstance(value, dict):
        return str(value.get("name") or value.get("id") or "")
    return str(value or "")


def _date_of(value: Any) -> str:
    """日期字段统一成 YYYY-MM-DD；空值、占位值（0000-00-00）归一成空串。"""
    text = str(value or "").strip()[:10]
    if not text or text.startswith("0000"):
        return ""
    return text


def _steps_text(steps: Any) -> str:
    """把测试的步骤数组拼成一段可读文本（操作 → 预期）。"""
    if not isinstance(steps, list):
        return ""
    lines: List[str] = []
    for index, step in enumerate(steps, start=1):
        if isinstance(step, dict):
            action = str(step.get("desc") or step.get("action") or "").strip()
            expect = str(step.get("expect") or step.get("expected") or "").strip()
        else:
            action, expect = str(step).strip(), ""
        if not action and not expect:
            continue
        line = f"{index}. {action}"
        if expect:
            line += f" → {expect}"
        lines.append(line)
    return "\n".join(lines)


def _normalize_test(row: dict) -> Dict[str, str]:
    """禅道测试 → 统一结构：步骤/描述填第一段正文，第二段留空。

    与需求一样带筛选用字段（priority / assigned_to / status / module /
    est_started / deadline），缺失一律补空串。
    """
    description = _steps_text(row.get("steps"))
    if not description:
        description = str(row.get("desc") or row.get("description") or "")
    return {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or row.get("name") or ""),
        "description": description,
        "outcome": "",
        "priority": str(row.get("pri") or row.get("priority") or ""),
        "assigned_to": _account_of(row.get("assignedTo")),
        "status": str(row.get("status") or ""),
        "module": _module_of(row.get("module")),
        "est_started": _date_of(row.get("estStarted") or row.get("begin")),
        "deadline": _date_of(row.get("deadline") or row.get("end")),
    }


def login(base: str, account: str, password: str, timeout: int = TIMEOUT) -> str:
    """用账号密码换取 token；成功返回 token 字符串。"""
    data = request(
        base, "POST", "/tokens",
        payload={"account": account, "password": password}, timeout=timeout,
    )
    token = ""
    if isinstance(data, dict):
        token = str(data.get("token") or "")
    if not token:
        raise ZentaoError("禅道登录成功但没有返回 token", kind="api")
    return token


def projects(base: str, token: str, timeout: int = TIMEOUT) -> List[Dict[str, str]]:
    """当前账号能看见的禅道项目列表。"""
    data = request(base, "GET", "/projects", token=token, timeout=timeout)
    return [
        {"id": str(row.get("id") or ""), "name": str(row.get("name") or "")}
        for row in _rows(data, "projects")
        if row.get("id") is not None
    ]


def stories(base: str, token: str, project_id: str, timeout: int = TIMEOUT) -> List[Dict[str, str]]:
    """某个禅道项目下的需求列表（规范化结构）。"""
    data = request(
        base, "GET", f"/projects/{project_id}/stories", token=token, timeout=timeout
    )
    return [_normalize_story(row) for row in _rows(data, "stories")]


def tests(base: str, token: str, project_id: str, timeout: int = TIMEOUT) -> List[Dict[str, str]]:
    """某个禅道项目下的测试列表（规范化结构）。"""
    data = request(
        base, "GET", f"/projects/{project_id}/testtasks", token=token, timeout=timeout
    )
    return [_normalize_test(row) for row in _rows(data, "testtasks")]


def object_detail(
    base: str,
    token: str,
    project_id: str,
    object_type: str,
    object_id: str,
    timeout: int = TIMEOUT,
) -> Dict[str, str]:
    """读取单条需求 / 测试的详情，补齐长文本。"""
    # 详情接口是禅道 REST v1 的顶级资源路径（/stories/{id}、/testtasks/{id}），
    # 不挂在 /projects/{project_id} 下；拼成嵌套路径会 404，表现成「需求不存在」。
    if object_type == "story":
        data = request(
            base, "GET", f"/stories/{object_id}",
            token=token, timeout=timeout,
        )
        return _normalize_story(_first(data, "story"))
    if object_type == "test":
        data = request(
            base, "GET", f"/testtasks/{object_id}",
            token=token, timeout=timeout,
        )
        return _normalize_test(_first(data, "testtask"))
    raise ZentaoError("不支持的禅道对象类型", kind="config")