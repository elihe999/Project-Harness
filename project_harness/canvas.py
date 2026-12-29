#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画布：文档解析 / 变换、图遍历与 XMind 生成（纯函数）。

与 export.py 同级同性质：不 import storage / bridge，不碰文件系统与界面，可以脱离应用单独测试。
画布内容以项目文件夹里的 JSON 文件为权威存储，本模块只负责「文本 <-> 文档对象」的换算
与文档内的变换；文件读写、索引与端点都在 storage / bridge 层。
"""
from __future__ import annotations

import base64
import copy
import io
import json
import math
import re
import uuid
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple, Union

CANVAS_DOC_VERSION = 1
NODE_KINDS = ("item", "case", "file", "sticky")
REF_KINDS = ("item", "case", "file")
MAX_CANVASES = 20
MAX_NODES = 200
MAX_EDGES = 400
CANVAS_NAME_MAX = 30
STICKY_TEXT_MAX = 500
STICKY_COLORS = ("default", "yellow", "green", "blue", "pink")
ZOOM_MIN = 0.25
ZOOM_MAX = 2.0
EXPORT_TEXT_MAX = 100
EDGE_LABEL_MAX = 30

XMIND_MIMETYPE = "application/vnd.xmind.workbook"
# 1x1 透明 PNG：部分 XMind 版本没有缩略图时不渲染预览（tasks D10）
_THUMBNAIL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

Doc = Dict[str, Any]


class CanvasError(Exception):
    """画布的可预期错误；kind 与桥接层回执一致，field 指出出错的字段。"""

    def __init__(self, message: str, kind: str = "validation", field: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.field = field

    def __str__(self) -> str:  # pragma: no cover - 只是为了异常展示一致
        return self.message


class CanvasCorruptError(CanvasError):
    """画布文件读不懂 / 结构不合法；reason 给出简短原因，便于界面提示。"""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message, kind="corrupt")
        self.reason = reason


class CanvasLimitError(CanvasError):
    """数量上限（画布 / 节点 / 连线）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, kind="limit")


class CanvasCycleError(CanvasError):
    """连线会形成环。"""

    def __init__(self, message: str = "不能形成循环关系") -> None:
        super().__init__(message, kind="cycle")


class CanvasIOError(CanvasError):
    """画布文件写入失败。"""

    def __init__(self, message: str = "本次修改未能保存，请检查项目文件夹") -> None:
        super().__init__(message, kind="io")


# ── 基础工具 ────────────────────────────────────────────────

_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\s]+')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {"%s%d" % (base, i) for base in ("COM", "LPT") for i in range(1, 10)}


def _is_number(value: Any) -> bool:
    """有限数值（拒绝 bool / NaN / Inf / 字符串）。"""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _stamp(now: Optional[str] = None) -> str:
    return now if now is not None else datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def sanitize_filename(name: str, fallback: str, reserved: bool = False) -> str:
    """通用文件名安全化：非法字符与空白转下划线、去首尾点与下划线、截断 80 字。

    reserved=True 时对 Windows 保留设备名加下划线前缀（CON.json 在 Windows 上写不出来）。
    """
    base = _UNSAFE_NAME.sub("_", (name or "").strip()).strip("._")[:80].strip("._")
    base = base or fallback
    if reserved:
        stem = base.split(".", 1)[0]
        if stem.upper() in _RESERVED_NAMES:
            base = "_" + base
    return base or fallback


def safe_canvas_filename(name: str) -> str:
    """画布名 -> 安全文件名（不含扩展名）。"""
    return sanitize_filename(name, "canvas", reserved=True)


def default_view() -> Dict[str, float]:
    return {"zoom": 1.0, "pan_x": 0.0, "pan_y": 0.0}


def empty_doc() -> Doc:
    """空画布文档；文件里不存画布名（名称以索引为唯一来源）。"""
    return {"version": CANVAS_DOC_VERSION, "nodes": [], "edges": [], "view": default_view()}


def dump_doc(doc: Doc) -> str:
    """文档 -> 规范化 JSON 文本（可直接用文本编辑器阅读与修改）。"""
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


# ── 解析 ────────────────────────────────────────────────────

def parse_doc(text: Union[str, bytes]) -> Doc:
    """JSON 文本 -> 规范化后的新文档；只做结构校验，不查数量上限。"""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            raise CanvasCorruptError("画布文件不是 UTF-8 文本", reason="编码错误")
    if not isinstance(text, str):
        raise CanvasCorruptError("画布文件内容不是文本")
    try:
        raw = json.loads(text)
    except (ValueError, TypeError):
        raise CanvasCorruptError("画布文件不是合法的 JSON", reason="JSON 解析失败")
    return _normalize_doc(raw)


def _normalize_doc(raw: Any) -> Doc:
    if not isinstance(raw, dict):
        raise CanvasCorruptError("画布文件的顶层必须是对象")
    version = raw.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise CanvasCorruptError("画布文件缺少合法的格式版本号", reason="版本号不合法")
    if version > CANVAS_DOC_VERSION:
        raise CanvasCorruptError("画布文件版本过新，请升级应用", reason="版本过新")
    nodes = _normalize_nodes(raw.get("nodes"))
    edges = _normalize_edges(raw.get("edges"), {node["id"] for node in nodes})
    return {
        "version": version,
        "nodes": nodes,
        "edges": edges,
        "view": _normalize_view(raw.get("view")),
    }


def _normalize_nodes(raw_nodes: Any) -> List[Doc]:
    if not isinstance(raw_nodes, list):
        raise CanvasCorruptError("画布文件的节点列表格式不正确")
    seen: Set[str] = set()
    nodes: List[Doc] = []
    for index, item in enumerate(raw_nodes, 1):
        if not isinstance(item, dict):
            raise CanvasCorruptError("第 %d 个节点不是对象" % index)
        node_id = item.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise CanvasCorruptError("第 %d 个节点缺少 id" % index)
        if node_id in seen:
            raise CanvasCorruptError("节点 id 重复：%s" % node_id)
        seen.add(node_id)
        kind = item.get("kind")
        if kind not in NODE_KINDS:
            raise CanvasCorruptError("节点 %s 的类型不在允许范围内" % node_id)
        x, y = item.get("x"), item.get("y")
        if not _is_number(x) or not _is_number(y):
            raise CanvasCorruptError("节点 %s 的坐标不是有效数值" % node_id)
        ref_id = item.get("ref_id", "")
        if not isinstance(ref_id, str):
            raise CanvasCorruptError("节点 %s 的引用对象格式不正确" % node_id)
        text = item.get("text", "")
        if not isinstance(text, str):
            raise CanvasCorruptError("节点 %s 的文字格式不正确" % node_id)
        color = item.get("color", "")
        if not isinstance(color, str):
            raise CanvasCorruptError("节点 %s 的颜色格式不正确" % node_id)
        if kind in REF_KINDS:
            if not ref_id.strip():
                raise CanvasCorruptError("引用节点 %s 缺少引用对象" % node_id)
            text, color = "", ""
        else:
            if ref_id.strip():
                raise CanvasCorruptError("便利贴 %s 不应带引用对象" % node_id)
            color = (color or "").strip() or "default"
            if color not in STICKY_COLORS:
                raise CanvasCorruptError("便利贴 %s 的颜色不在调色板内" % node_id)
        nodes.append({
            "id": node_id,
            "kind": kind,
            "ref_id": ref_id,
            "text": text,
            "color": color,
            "x": float(x),
            "y": float(y),
            "created_at": _text(item.get("created_at")),
            "updated_at": _text(item.get("updated_at")),
        })
    return nodes


def _normalize_edges(raw_edges: Any, node_ids: Set[str]) -> List[Doc]:
    if not isinstance(raw_edges, list):
        raise CanvasCorruptError("画布文件的连线列表格式不正确")
    seen_ids: Set[str] = set()
    pairs: Set[Tuple[str, str]] = set()
    edges: List[Doc] = []
    for index, item in enumerate(raw_edges, 1):
        if not isinstance(item, dict):
            raise CanvasCorruptError("第 %d 条连线不是对象" % index)
        edge_id = item.get("id")
        if not isinstance(edge_id, str) or not edge_id.strip():
            raise CanvasCorruptError("第 %d 条连线缺少 id" % index)
        if edge_id in seen_ids:
            raise CanvasCorruptError("连线 id 重复：%s" % edge_id)
        seen_ids.add(edge_id)
        from_id, to_id = item.get("from_id"), item.get("to_id")
        if not isinstance(from_id, str) or not isinstance(to_id, str):
            raise CanvasCorruptError("连线 %s 的端点格式不正确" % edge_id)
        if from_id not in node_ids or to_id not in node_ids:
            raise CanvasCorruptError("连线 %s 指向了不存在的节点" % edge_id)
        if from_id == to_id:
            raise CanvasCorruptError("连线 %s 连到了自己" % edge_id)
        if (from_id, to_id) in pairs:
            raise CanvasCorruptError("连线 %s 与已有连线重复" % edge_id)
        pairs.add((from_id, to_id))
        edges.append({
            "id": edge_id,
            "from_id": from_id,
            "to_id": to_id,
            "label": _text(item.get("label")),
            "created_at": _text(item.get("created_at")),
        })
    if _has_cycle(edges):
        raise CanvasCorruptError("画布文件里的连线形成了循环")
    return edges


def _normalize_view(raw: Any) -> Dict[str, float]:
    if not isinstance(raw, dict):
        return default_view()
    zoom, pan_x, pan_y = raw.get("zoom"), raw.get("pan_x"), raw.get("pan_y")
    if not (_is_number(zoom) and _is_number(pan_x) and _is_number(pan_y)):
        return default_view()
    if not (ZOOM_MIN <= float(zoom) <= ZOOM_MAX):
        return default_view()
    return {"zoom": float(zoom), "pan_x": float(pan_x), "pan_y": float(pan_y)}


# ── 图 ──────────────────────────────────────────────────────

def _adjacency(doc: Doc) -> Dict[str, List[str]]:
    table: Dict[str, List[str]] = {}
    for edge in doc.get("edges") or []:
        table.setdefault(edge["from_id"], []).append(edge["to_id"])
    return table


def _has_cycle(edges: List[Doc]) -> bool:
    adjacency: Dict[str, List[str]] = {}
    indegree: Dict[str, int] = {}
    for edge in edges:
        adjacency.setdefault(edge["from_id"], []).append(edge["to_id"])
        indegree.setdefault(edge["from_id"], 0)
        indegree[edge["to_id"]] = indegree.get(edge["to_id"], 0) + 1
    queue = [node for node, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency.get(current, []):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return visited != len(indegree)


def would_cycle(doc: Doc, from_id: str, to_id: str) -> bool:
    """从 to_id 沿既有有向边能否走回 from_id；能走回即成环。"""
    adjacency = _adjacency(doc)
    stack = [to_id]
    seen: Set[str] = set()
    while stack:
        current = stack.pop()
        if current == from_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(adjacency.get(current, []))
    return False


def walk_tree(doc: Doc, root_id: str) -> Dict[str, Any]:
    """从根沿有向连线 BFS：每个节点只出现一次，挂在最先发现它的父节点下。"""
    node_ids = {node["id"] for node in doc.get("nodes") or []}
    if root_id not in node_ids:
        raise CanvasError("根节点不在画布内", field="root_id")
    adjacency = _adjacency(doc)
    order = [root_id]
    parent: Dict[str, str] = {}
    seen: Set[str] = {root_id}
    queue = [root_id]
    while queue:
        current = queue.pop(0)
        for nxt in adjacency.get(current, []):
            if nxt in seen:
                continue
            seen.add(nxt)
            parent[nxt] = current
            order.append(nxt)
            queue.append(nxt)
    return {"order": order, "parent": parent, "skipped": len(node_ids) - len(order)}


# ── 文档变换 ────────────────────────────────────────────────

def _find_node(doc: Doc, node_id: str) -> Doc:
    for node in doc.get("nodes") or []:
        if node.get("id") == node_id:
            return node
    raise CanvasError("节点不存在或已被删除", kind="not_found")


def validate_new_node(doc: Doc, kind: str) -> None:
    if kind not in NODE_KINDS:
        raise CanvasError("节点类型不正确", field="kind")
    if len(doc.get("nodes") or []) >= MAX_NODES:
        raise CanvasLimitError("画布元素已达上限（%d）" % MAX_NODES)


def validate_new_edge(doc: Doc, from_id: str, to_id: str) -> None:
    node_ids = {node["id"] for node in doc.get("nodes") or []}
    for node_id in (from_id, to_id):
        if node_id not in node_ids:
            raise CanvasError("节点不存在或已被删除", kind="not_found")
    if from_id == to_id:
        raise CanvasError("不能连接到节点自身", field="to_id")
    for edge in doc.get("edges") or []:
        if edge["from_id"] == from_id and edge["to_id"] == to_id:
            raise CanvasError("连线已存在", field="to_id")
    if len(doc.get("edges") or []) >= MAX_EDGES:
        raise CanvasLimitError("连线已达上限（%d）" % MAX_EDGES)
    if would_cycle(doc, from_id, to_id):
        raise CanvasCycleError()


def add_node(
    doc: Doc,
    kind: str,
    ref_id: str = "",
    x: float = 0.0,
    y: float = 0.0,
    text: str = "",
    color: str = "",
    node_id: Optional[str] = None,
    now: Optional[str] = None,
) -> Doc:
    validate_new_node(doc, kind)
    ref = (ref_id or "").strip() if isinstance(ref_id, str) else ""
    body, tint = "", ""
    if kind in REF_KINDS:
        if not ref:
            raise CanvasError("请选择要添加的对象", field="ref_id")
    else:
        if ref:
            raise CanvasError("便利贴不能引用其它对象", field="ref_id")
        body = text if isinstance(text, str) else ""
        if len(body) > STICKY_TEXT_MAX:
            raise CanvasError("便利贴文字最多 %d 字" % STICKY_TEXT_MAX, field="text")
        tint = (color or "").strip() if isinstance(color, str) else ""
        tint = tint or "default"
        if tint not in STICKY_COLORS:
            raise CanvasError("便利贴颜色不在调色板内", field="color")
    if not _is_number(x):
        raise CanvasError("横坐标不是有效数值", field="x")
    if not _is_number(y):
        raise CanvasError("纵坐标不是有效数值", field="y")
    stamp = _stamp(now)
    node = {
        "id": node_id or ("n_%s" % uuid.uuid4().hex),
        "kind": kind,
        "ref_id": ref,
        "text": body,
        "color": tint,
        "x": float(x),
        "y": float(y),
        "created_at": stamp,
        "updated_at": stamp,
    }
    result = copy.deepcopy(doc)
    result.setdefault("nodes", []).append(node)
    return result


def update_node(doc: Doc, node_id: str, fields: Dict[str, Any], now: Optional[str] = None) -> Doc:
    allowed = ("x", "y", "text", "color")
    fields = dict(fields or {})
    for key in fields:
        if key not in allowed:
            raise CanvasError("不允许修改字段：%s" % key, field=key)
    result = copy.deepcopy(doc)
    node = _find_node(result, node_id)
    changed = False
    for key in ("x", "y"):
        if key in fields:
            if not _is_number(fields[key]):
                raise CanvasError("坐标不是有效数值", field=key)
            value = float(fields[key])
            if value != node[key]:
                node[key] = value
                changed = True
    for key in ("text", "color"):
        if key in fields:
            if node.get("kind") != "sticky":
                raise CanvasError("只有便利贴能修改文字与颜色", field=key)
            if key == "text":
                value = fields[key] if isinstance(fields[key], str) else None
                if value is None:
                    raise CanvasError("便利贴文字必须是文本", field="text")
                if len(value) > STICKY_TEXT_MAX:
                    raise CanvasError("便利贴文字最多 %d 字" % STICKY_TEXT_MAX, field="text")
            else:
                value = (fields[key] or "").strip() if isinstance(fields[key], str) else None
                if value is None:
                    raise CanvasError("便利贴颜色格式不正确", field="color")
                value = value or "default"
                if value not in STICKY_COLORS:
                    raise CanvasError("便利贴颜色不在调色板内", field="color")
            if value != node.get(key):
                node[key] = value
                changed = True
    if changed:
        node["updated_at"] = _stamp(now)
    return result


def remove_node(doc: Doc, node_id: str) -> Tuple[Doc, List[str]]:
    """删除节点并级联删除关联连线；返回（新文档, 被删连线 id 列表）。"""
    _find_node(doc, node_id)
    result = copy.deepcopy(doc)
    result["nodes"] = [node for node in result["nodes"] if node["id"] != node_id]
    removed = [edge["id"] for edge in result.get("edges") or []
               if node_id in (edge["from_id"], edge["to_id"])]
    drop = set(removed)
    result["edges"] = [edge for edge in result.get("edges") or [] if edge["id"] not in drop]
    return result, removed


def add_edge(
    doc: Doc,
    from_id: str,
    to_id: str,
    edge_id: Optional[str] = None,
    now: Optional[str] = None,
) -> Doc:
    validate_new_edge(doc, from_id, to_id)
    edge = {
        "id": edge_id or ("e_%s" % uuid.uuid4().hex),
        "from_id": from_id,
        "to_id": to_id,
        "label": "",
        "created_at": _stamp(now),
    }
    result = copy.deepcopy(doc)
    result.setdefault("edges", []).append(edge)
    return result


# 自动画图的排版：工单按类型分列，一列放满 AUTODRAW_ROWS_PER_COLUMN 个后换下一列
AUTODRAW_MARGIN = 60.0
AUTODRAW_COLUMN_GAP = 250.0
AUTODRAW_ROW_GAP = 96.0
AUTODRAW_ROWS_PER_COLUMN = 8
AUTODRAW_PARENT_LABEL = "父级"
AUTODRAW_CASE_LABEL = "用例"


def plan_autodraw(
    doc: Doc,
    items: List[Dict[str, Any]],
    links: List[Dict[str, Any]],
    now: Optional[str] = None,
    cases: Optional[List[Dict[str, Any]]] = None,
    case_links: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """把所有工单（以及它们关联的测试用例）铺到画布上，并把关系画成连线。

    items: [{"id", "type"}]，调用方按类型、编号排好序；
    links: [{"from_item_id", "to_item_id", "relation_label"}]（父子关系也整理在这里）；
    cases: [{"id", "number"}] 要上画布的用例，单独成块排在工单列的右侧；
    case_links: [{"item_id", "case_id"}]，画成 工单 → 用例、标签「用例」的连线。
    已经在画布上的工单 / 用例不重复添加、不挪位置；已有同向连线、成环的连线跳过。
    返回 {"doc": 新文档, "added_nodes": n, "added_edges": n, "skipped_edges": n}。
    """
    result = copy.deepcopy(doc)
    result.setdefault("nodes", [])
    result.setdefault("edges", [])
    cases = cases or []
    case_links = case_links or []
    placed = {node["ref_id"]: node["id"] for node in result["nodes"]
              if node.get("kind") == "item" and node.get("ref_id")}
    placed_cases = {node["ref_id"]: node["id"] for node in result["nodes"]
                    if node.get("kind") == "case" and node.get("ref_id")}
    missing = [item for item in items if item.get("id") and item["id"] not in placed]
    missing_cases = [case for case in cases
                     if case.get("id") and case["id"] not in placed_cases]
    if len(result["nodes"]) + len(missing) + len(missing_cases) > MAX_NODES:
        raise CanvasLimitError(
            "画布元素上限（%d）：项目里有 %d 条工单、%d 条关联用例，先删掉一些节点再自动画图"
            % (MAX_NODES, len(items), len(cases)))
    # 新节点排到现有内容的右侧，不跟已经摆好的节点叠在一起
    start_x = AUTODRAW_MARGIN
    if result["nodes"]:
        start_x = max(node["x"] for node in result["nodes"]) + AUTODRAW_COLUMN_GAP
    stamp = _stamp(now)
    column, row, current_type = 0, 0, None
    for item in missing:
        if item.get("type") != current_type:
            column = 0 if current_type is None else column + 1
            row = 0
            current_type = item.get("type")
        elif row >= AUTODRAW_ROWS_PER_COLUMN:
            column += 1
            row = 0
        node_id = "n_%s" % uuid.uuid4().hex
        result["nodes"].append({
            "id": node_id,
            "kind": "item",
            "ref_id": item["id"],
            "text": "",
            "color": "",
            "x": start_x + column * AUTODRAW_COLUMN_GAP,
            "y": AUTODRAW_MARGIN + row * AUTODRAW_ROW_GAP,
            "created_at": stamp,
            "updated_at": stamp,
        })
        placed[item["id"]] = node_id
        row += 1

    if missing_cases:
        # 用例排在工单列的右边，按「来源工单的高度」排序：连线尽量横着走，少穿过别的节点
        heights = {node["id"]: node["y"] for node in result["nodes"]
                   if node.get("kind") == "item"}
        order: Dict[str, float] = {}
        for link in case_links:
            case_ref = link.get("case_id")
            top = heights.get(placed.get(link.get("item_id") or ""))
            if case_ref and top is not None:
                order[case_ref] = min(order.get(case_ref, top), top)
        missing_cases.sort(key=lambda case: (
            order.get(case["id"], AUTODRAW_MARGIN + AUTODRAW_ROWS_PER_COLUMN * AUTODRAW_ROW_GAP),
            case["id"]))
        column = 0 if current_type is None else column + 1
        row = 0
        for case in missing_cases:
            if row >= AUTODRAW_ROWS_PER_COLUMN:
                column += 1
                row = 0
            node_id = "n_%s" % uuid.uuid4().hex
            result["nodes"].append({
                "id": node_id,
                "kind": "case",
                "ref_id": case["id"],
                "text": "",
                "color": "",
                "x": start_x + column * AUTODRAW_COLUMN_GAP,
                "y": AUTODRAW_MARGIN + row * AUTODRAW_ROW_GAP,
                "created_at": stamp,
                "updated_at": stamp,
            })
            placed_cases[case["id"]] = node_id
            row += 1

    pairs = {(edge["from_id"], edge["to_id"]) for edge in result["edges"]}
    added_edges, skipped_edges = 0, 0
    for link in links:
        from_id = placed.get(link.get("from_item_id") or "")
        to_id = placed.get(link.get("to_item_id") or "")
        if not from_id or not to_id or from_id == to_id or (from_id, to_id) in pairs:
            continue
        if len(result["edges"]) >= MAX_EDGES:
            raise CanvasLimitError("连线已达上限（%d）" % MAX_EDGES)
        if would_cycle(result, from_id, to_id):
            skipped_edges += 1
            continue
        label = (link.get("relation_label") or "").strip()
        result["edges"].append({
            "id": "e_%s" % uuid.uuid4().hex,
            "from_id": from_id,
            "to_id": to_id,
            "label": label[:EDGE_LABEL_MAX],
            "created_at": stamp,
        })
        pairs.add((from_id, to_id))
        added_edges += 1
    for link in case_links:
        from_id = placed.get(link.get("item_id") or "")
        to_id = placed_cases.get(link.get("case_id") or "")
        if not from_id or not to_id or (from_id, to_id) in pairs:
            continue
        if len(result["edges"]) >= MAX_EDGES:
            raise CanvasLimitError("连线已达上限（%d）" % MAX_EDGES)
        if would_cycle(result, from_id, to_id):
            skipped_edges += 1
            continue
        result["edges"].append({
            "id": "e_%s" % uuid.uuid4().hex,
            "from_id": from_id,
            "to_id": to_id,
            "label": AUTODRAW_CASE_LABEL,
            "created_at": stamp,
        })
        pairs.add((from_id, to_id))
        added_edges += 1
    return {"doc": result,
            "added_nodes": len(missing) + len(missing_cases),
            "added_edges": added_edges,
            "skipped_edges": skipped_edges}


def remove_edge(doc: Doc, edge_id: str) -> Doc:
    for edge in doc.get("edges") or []:
        if edge.get("id") == edge_id:
            result = copy.deepcopy(doc)
            result["edges"] = [item for item in result["edges"] if item["id"] != edge_id]
            return result
    raise CanvasError("连线不存在或已被删除", kind="not_found")


def set_edge_label(doc: Doc, edge_id: str, label: str) -> Doc:
    """设置 / 清除连线标签；空串表示清除。标签是画布私有信息，不参与项目文档导出。"""
    text = (label or "").strip() if isinstance(label, str) else None
    if text is None:
        raise CanvasError("连线标签必须是文本", field="label")
    if len(text) > EDGE_LABEL_MAX:
        raise CanvasError("连线标签最多 %d 字" % EDGE_LABEL_MAX, field="label")
    result = copy.deepcopy(doc)
    for edge in result.get("edges") or []:
        if edge.get("id") == edge_id:
            edge["label"] = text
            return result
    raise CanvasError("连线不存在或已被删除", kind="not_found")


def set_view(doc: Doc, zoom: float, pan_x: float, pan_y: float) -> Doc:
    for name, value in (("zoom", zoom), ("pan_x", pan_x), ("pan_y", pan_y)):
        if not _is_number(value):
            raise CanvasError("%s 不是有效数值" % name, field=name)
    if not (ZOOM_MIN <= float(zoom) <= ZOOM_MAX):
        raise CanvasError(
            "缩放比例需在 %d%%–%d%% 之间" % (int(ZOOM_MIN * 100), int(ZOOM_MAX * 100)),
            field="zoom",
        )
    result = copy.deepcopy(doc)
    result["view"] = {"zoom": float(zoom), "pan_x": float(pan_x), "pan_y": float(pan_y)}
    return result


# ── XMind ───────────────────────────────────────────────────

def build_xmind(doc: Doc, root_id: str, summaries: Dict[str, str], title: str = "") -> bytes:
    """把画布按 walk_tree 的树形结构导出为 XMind（2020+ 的 ZIP + JSON 格式）。"""
    tree = walk_tree(doc, root_id)
    mapping = summaries or {}
    topics: Dict[str, Dict[str, Any]] = {}
    for node_id in tree["order"]:
        topics[node_id] = {
            "id": uuid.uuid4().hex,
            "class": "topic",
            "title": str(mapping.get(node_id, "") or ""),
        }
    labels = {
        (edge["from_id"], edge["to_id"]): (edge.get("label") or "")
        for edge in doc.get("edges") or []
    }
    for node_id in tree["order"][1:]:
        parent_id = tree["parent"].get(node_id)
        if not parent_id:
            continue
        attached = topics[parent_id].setdefault("children", {}).setdefault("attached", [])
        attached.append(topics[node_id])
        label = labels.get((parent_id, node_id), "")
        if label:
            # 父-子主题带不了连线标签，放进子主题的备注，导出不丢信息
            topics[node_id]["notes"] = {"plain": {"content": label}}
    root_topic = topics[root_id]
    root_topic["structureClass"] = "org.xmind.ui.map.unbalanced"

    sheet_id = uuid.uuid4().hex
    content = [{
        "id": sheet_id,
        "class": "sheet",
        "title": title or "",
        "rootTopic": root_topic,
    }]
    metadata = {
        "dataStructureVersion": "3",
        "layoutEngineVersion": "5",
        "activeSheetId": sheet_id,
        "creator": {"name": "project-harness"},
    }
    manifest = {
        "file-entries": {
            "content.json": {"media-type": "application/json"},
            "metadata.json": {"media-type": "application/json"},
            "Thumbnails/thumbnail.png": {"media-type": "image/png"},
        }
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        info = zipfile.ZipInfo("mimetype")
        archive.writestr(info, XMIND_MIMETYPE, compress_type=zipfile.ZIP_STORED)
        archive.writestr("content.json", json.dumps(content, ensure_ascii=False))
        archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False))
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("Thumbnails/thumbnail.png", _THUMBNAIL_PNG)
    return buffer.getvalue()

