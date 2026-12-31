#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桥接层：前端（HTML/JS）可以调用的全部方法。

前端通过两种方式调用这里的公开方法，返回值统一是字典：
- 窗口模式：pywebview 把 Api 对象的公开方法挂到 window.pywebview.api 上；
- 浏览器模式：webapp.py 把 POST /api/<方法名> 转发给同名方法。

约定：
- 返回 {"ok": True, ...数据} 或 {"ok": False, "error": 原因, "kind": 类别, "field": 出错字段}。
  可预期的错误（校验、重名、对象不存在）一律用返回值表达，不抛异常：pywebview 会把异常
  打成一屏 traceback，前端也拿不到结构化信息。
- pywebview 用方法的形参名生成 JS 包装函数，所以公开方法必须是具名参数；套装饰器时必须
  保留 __signature__，否则参数会被解析成 *args 而丢失。
- 对象上不以 _ 开头的属性都会被 pywebview 暴露（对象还会被递归展开），所以内部状态一律私有。
"""
from __future__ import annotations

import base64
import binascii
import functools
import inspect
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from . import (
    __version__,
    aicoder,
    automation,
    canvas,
    coding_tasks,
    codetests,
    environment,
    export,
    secrets,
    terminal,
    todoist,
    zentao,
)
from .models import (
    FILE_KIND_LABELS,
    ITERATION_KIND_LABELS,
    LINK_RELATION_LABELS,
    ACTIVITY_FIELD_LABELS,
    TEST_RESULT_LABELS,
    VERIFICATION_RESULT_LABELS,
    TYPE_COLORS,
    Activity,
    ItemLink,
    ItemRun,
    ItemVerification,
    ItemType,
    Iteration,
    Project,
    ProjectFile,
    StatusDef,
    TestCase,
    TestPlan,
    TestRun,
    WorkItem,
    SPEC_PHASE_LABELS,
    file_kind,
)
from .storage import (
    CODING_MAX_RUNNING_DEFAULT,
    DuplicateNameError,
    NotFoundError,
    Store,
    ValidationError,
    normalize_workspace_path,
)

# 验收命令单次执行的超时上限（秒），与 codetests 保持一致
_VERIFY_TIMEOUT = 180

# 画布导出：XMind 另存为的过滤器文案与单次写入的大小上限
XMIND_FILTER = ("XMind 文件 (*.xmind)",)
_SAVE_BYTES_LIMIT = 10 * 1024 * 1024

# 画布上的图片 / 音频 / 视频预览都现读本机文件，只服务认得出来的格式。
# webapp 整份响应走流式、Range 只读请求的那一段，不把视频整个读进内存。
IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
    ".heic": "image/heic",
}
AUDIO_MIME = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".m4a": "audio/mp4",
    ".wma": "audio/x-ms-wma",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".amr": "audio/amr",
    ".mid": "audio/midi",
    ".midi": "audio/midi",
}
VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
    ".ts": "video/mp2t",
    ".3gp": "video/3gpp",
    ".rmvb": "application/vnd.rn-realmedia-vbr",
}
MEDIA_MIME = {**IMAGE_MIME, **AUDIO_MIME, **VIDEO_MIME}

_UNSAFE_FILENAME = '<>:"/\\|?*'
PROJECT_FIELDS = ("id", "name", "description", "status", "path")
# type 只在新建时生效：一条工单属于哪个类型，创建之后就不再变
WORK_ITEM_FIELDS = (
    "id", "type", "title", "description", "outcome", "status", "priority", "start_at", "end_at",
    "iteration_id", "parent_id", "spec_phase",
)
ITERATION_FIELDS = ("id", "name", "kind", "start_at", "end_at", "description")
ITEM_TYPE_FIELDS = ("key", "name", "prefix", "detail_title", "extra_title", "color")
ITEM_STATUS_FIELDS = ("key", "label", "role")


def open_directory(path: str) -> None:
    """用系统文件管理器打开目录。"""
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def safe_filename(name: str) -> str:
    for char in _UNSAFE_FILENAME:
        name = name.replace(char, "_")
    return name.strip(" .") or "export"


def _fail(message: str, kind: str = "error", field: Optional[str] = None) -> Dict[str, Any]:
    result: Dict[str, Any] = {"ok": False, "error": message, "kind": kind}
    if field:
        result["field"] = field
    return result


def _is_http_url(value: str) -> bool:
    """是不是合法的 http/https 地址（有 scheme 且 netloc 非空）。"""
    try:
        parsed = urlparse((value or "").strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _endpoint(func: Optional[Callable] = None, *, validation_field: Optional[str] = None):
    """把存储层的可预期错误转成 {"ok": False} 返回值，并保留签名供 pywebview 解析参数名。"""

    def decorate(method: Callable) -> Callable:
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            try:
                payload = method(self, *args, **kwargs)
            except DuplicateNameError as exc:
                return _fail(str(exc), kind="duplicate", field=exc.field or "name")
            except ValidationError as exc:
                # 校验错误自己指明了字段（比如日期的先后）就标在那个字段上，否则用方法默认的字段
                return _fail(str(exc), kind="validation", field=exc.field or validation_field)
            except NotFoundError as exc:
                return _fail(str(exc), kind="not_found")
            except canvas.CanvasError as exc:
                # 画布错误自带 kind / field，原样透传（validation / limit / cycle / missing / corrupt / io / not_found）
                return _fail(str(exc), kind=exc.kind, field=exc.field)
            if "ok" in payload:  # 方法内部已经给出了失败结果，原样返回
                return payload
            return {"ok": True, **payload}

        # functools.wraps 不会复制签名；getfullargspec 会优先读取 __signature__
        wrapper.__signature__ = inspect.signature(method)  # type: ignore[attr-defined]
        return wrapper

    return decorate if func is None else decorate(func)


# 允许从页面提交的字段（number、project_id 由存储层维护；steps 是列表，单独校验）
TEST_CASE_FIELDS = ("id", "title", "precondition", "priority", "status")
TEST_PLAN_FIELDS = ("id", "name", "description", "status", "start_at", "end_at")
# 资料可修改的字段（真实 path 只能通过 relocate_project_file 改）
PROJECT_FILE_FIELDS = ("vpath", "note")
# 扫描文件夹时跳过的目录名：避免把版本库、依赖和缓存一起登记进来
_SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv"}
_MAX_SNAPSHOT_FILES = 500


def _fields(data: Any, allowed: tuple) -> Dict[str, str]:
    """只保留允许提交的字段，缺省的键不返回（交给存储层用默认值）。"""
    if not isinstance(data, dict):
        raise ValidationError("提交的数据格式不正确")
    result = {}
    for key in allowed:
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValidationError(f"字段 {key} 必须是文本")
        result[key] = value
    return result


def _project_json(project: Project, **extra) -> Dict[str, Any]:
    data = asdict(project)
    data.update(extra)
    return data


def _type_json(item_type: ItemType) -> Dict[str, Any]:
    """类型定义 + 前端直接要用的解析结果（两段正文的标题）。"""
    data = asdict(item_type)
    data["detail"] = item_type.detail
    data["extra"] = item_type.extra
    return data


def _status_json(status: StatusDef) -> Dict[str, Any]:
    """项目级状态定义：key / 名称 / 类别 / 顺序 / 是否内置。"""
    return {
        "key": status.key,
        "label": status.label,
        "role": status.role,
        "position": status.position,
        "builtin": status.builtin,
        "role_label": status.role_label,
    }


def _item_json(item: WorkItem) -> Dict[str, Any]:
    # item_type 是读取时带出来的类型定义，单独放在 types 里了，不跟着每条工单重复发送
    data = {key: value for key, value in asdict(item).items() if key != "item_type"}
    data["ref"] = item.ref
    data["type_name"] = item.type_name
    data["spec_phase_label"] = item.spec_phase_label
    data["spec_phase_index"] = item.spec_phase_index
    return data


def _steps_payload(data: Any) -> Optional[list]:
    """步骤是列表，_fields 只认字符串，这里单独过一遍。没传 steps 返回 None（表示不动步骤）。"""
    if not isinstance(data, dict):
        raise ValidationError("提交的数据格式不正确")
    raw = data.get("steps")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValidationError("步骤格式不正确", field="steps")
    steps = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValidationError("步骤格式不正确", field="steps")
        action, expected = entry.get("action"), entry.get("expected")
        for value in (action, expected):
            if value is not None and not isinstance(value, str):
                raise ValidationError("步骤内容必须是文本", field="steps")
        steps.append({"action": action or "", "expected": expected or ""})
    return steps


def _case_ids_payload(data: Any) -> Optional[list]:
    """计划勾选的用例 id 列表；没传返回 None（表示不改动已有的执行清单）。"""
    if not isinstance(data, dict):
        raise ValidationError("提交的数据格式不正确")
    raw = data.get("case_ids")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValidationError("用例清单格式不正确", field="case_ids")
    for case_id in raw:
        if not isinstance(case_id, str):
            raise ValidationError("用例清单格式不正确", field="case_ids")
    return raw


def _case_json(case: TestCase) -> Dict[str, Any]:
    data = asdict(case)  # steps 已经是 [{position, action, expected}] 形状
    data["ref"] = case.ref
    data["status_label"] = case.status_label
    data["priority_label"] = case.priority_label
    return data


def _plan_json(plan: TestPlan) -> Dict[str, Any]:
    data = asdict(plan)
    data["status_label"] = plan.status_label
    data["executed"] = plan.executed
    return data


def _run_json(run: TestRun) -> Dict[str, Any]:
    data = asdict(run)
    data["result_label"] = run.result_label
    data["case_priority_label"] = run.case_priority_label
    return data


def _file_json(file: ProjectFile) -> Dict[str, Any]:
    """资料记录 + 实时状态：missing / kind 都不落库，每次读取时按真实路径算。"""
    data = asdict(file)
    real = Path(file.path)
    data["name"] = real.name or file.vpath.rsplit("/", 1)[-1]
    data["folder"] = file.vpath.rsplit("/", 1)[0] if "/" in file.vpath else ""
    data["missing"] = not real.is_file()
    kind = file_kind(file.path or file.vpath)
    data["kind"] = kind
    data["kind_label"] = FILE_KIND_LABELS[kind]
    return data


def _verification_json(verification: ItemVerification) -> Dict[str, Any]:
    data = asdict(verification)
    data["last_result_label"] = verification.last_result_label
    return data


def _item_run_json(run: ItemRun) -> Dict[str, Any]:
    data = asdict(run)
    data["kind_label"] = run.kind_label
    data["result_label"] = run.result_label
    return data


def _iteration_json(iteration: Iteration) -> Dict[str, Any]:
    data = asdict(iteration)
    data["kind_label"] = iteration.kind_label
    return data


def _link_json(link: ItemLink) -> Dict[str, Any]:
    data = asdict(link)
    data["relation_label"] = link.relation_label
    return data


def _activity_json(activity: Activity) -> Dict[str, Any]:
    data = asdict(activity)
    data["field_label"] = activity.field_label
    return data


def _coding_task_json(task, position: Optional[int] = None) -> Dict[str, Any]:
    """执行任务的展示形态：dataclass 字段 + 前端要用的状态文案 / 活跃标记 / 排队位次。"""
    data = asdict(task)
    data["status_label"] = task.status_label
    data["view_mode_label"] = task.view_mode_label
    data["active"] = task.active
    if task.status == "queued":
        data["queue_position"] = position
    return data


def _folder_json(folder) -> Dict[str, Any]:
    """虚拟文件夹 + 展示用拆段：name 是最后一段，folder 是父目录路径。"""
    data = asdict(folder)
    data["name"] = folder.path.rsplit("/", 1)[-1]
    data["folder"] = folder.path.rsplit("/", 1)[0] if "/" in folder.path else ""
    return data


def _join_vpath(prefix: str, name: str) -> str:
    """把虚拟目录前缀和文件名拼成 vpath；前缀由 Store 统一校验。"""
    cleaned = (prefix or "").replace("\\", "/").strip("/")
    return f"{cleaned}/{name}" if cleaned else name


class Api:
    """前端可调用的方法集合。业务逻辑都在 Store，这里只做参数整理和结果包装。"""

    def __init__(self, store: Store, mode: str = "window", start_scheduler: bool = True) -> None:
        self._store = store
        self._mode = mode
        self._dialogs = None  # attach_dialogs() 注入；浏览器模式下没有原生对话框
        # 最近一次代码扫描的结果，按项目 id 记着：运行时靠它拿「这个源文件对应哪些测试文件」
        self._code_scan: Dict[str, Dict[str, Any]] = {}
        # 内嵌终端会话：会话 id -> TermSession；后台线程读伪终端，前端轮询取增量
        self._terminals: Dict[str, "terminal.TermSession"] = {}
        self._terminal_lock = threading.RLock()
        # 自动化调度器：随 Api 启动（进程级单例），应用退出时由 _shutdown_automation 停止
        self._scheduler: Optional[automation.Scheduler] = None
        if start_scheduler:
            self._scheduler = automation.Scheduler(store, self._automation_client_factory)
            self._scheduler.start()
        # 自动 vibe coding 任务管理器：启动时先把上次遗留的活跃任务标成 lost；
        # 监督线程在第一次启动任务时才起（没有任务时不占后台线程；测试传
        # start_scheduler=False 时不起线程，可手动 tick 保证确定性）
        self._background = bool(start_scheduler)
        # AI 开发工具探测结果：首次检测后缓存在进程内，直到应用关闭；前端点刷新传 refresh=True 重扫
        self._coding_tools: Optional[List[Dict[str, Any]]] = None
        self._coding = coding_tasks.CodingTaskManager(store, autostart=False)
        self._coding.on_task_succeeded = self._on_coding_task_succeeded
        self._coding.reconcile()
        self._sync_coding_limits()  # 并发上限按设置里的值起效（默认 2）

    def _automation_client_factory(self) -> "automation.ZentaoClient":
        """每次执行现读配置构造禅道客户端（配置在执行之间可能被改过）。"""
        cfg = self._zentao_config()
        return automation.ZentaoClient(cfg["effective"], cfg["account"], cfg["password"])

    def _shutdown_automation(self) -> None:
        """应用退出时停止调度分发（进行中的执行由启动恢复兜底修复）。"""
        if self._scheduler is not None:
            self._scheduler.stop()
            self._scheduler = None

    def _shutdown_coding(self) -> None:
        """应用退出时关掉编码任务会话，把遗留的活跃任务标成 lost。"""
        if self._coding is not None:
            self._coding.shutdown()
            self._coding = None

    def _shutdown(self) -> None:
        """应用退出清理：停自动化调度与编码任务管理器。"""
        self._shutdown_automation()
        self._shutdown_coding()

    def _attach_dialogs(self, dialogs) -> None:
        self._dialogs = dialogs

    # ── 只读 ────────────────────────────────────────────────

    @_endpoint()
    def app_info(self) -> Dict[str, Any]:
        return {
            "version": __version__,
            "db_path": str(self._store.db_path),
            "mode": self._mode,
            "has_dialogs": self._dialogs is not None,
            "settings": self._public_settings(),
            "types": [_type_json(item_type) for item_type in self._store.list_item_types()],
            "type_colors": list(TYPE_COLORS),
        }

    # ── 设置 ────────────────────────────────────────────────

    @_endpoint()
    def get_settings(self) -> Dict[str, Any]:
        """界面偏好等设置项（主题、上次选中的项目……），存在数据库里。

        机密项一律返回空串：界面上只需要知道“填过没有”，明文不出后端。
        """
        return {"settings": self._public_settings()}

    def _public_settings(self) -> Dict[str, str]:
        """给页面看的那份设置：机密项的值抹掉。填过没有看 ``todoist_status().has_token``。

        只返回库里真存着的项（偏离默认值的那一档），默认值的兜底由调用方负责：
        前端 ``codingMaxRunning()`` 与后端 ``_sync_coding_limits()`` 各自兜底，
        这里补默认值会破坏「settings 只存偏离默认的项」这个约定。
        """
        return {
            key: ("" if key in secrets.SECRET_KEYS else value)
            for key, value in self._store.get_settings().items()
        }

    def _sync_coding_limits(self) -> None:
        """把设置里的并发上限同步给任务管理器（设置一改就生效，不用重启应用）。"""
        if self._coding is None:
            return
        raw = (self._store.get_settings().get("coding_max_running") or "").strip()
        try:
            count = int(raw)
        except ValueError:
            count = CODING_MAX_RUNNING_DEFAULT
        self._coding.set_max_running(count)

    @_endpoint(validation_field="setting")
    def save_setting(self, key: str, value: str = "") -> Dict[str, Any]:
        """保存一项设置，空值表示清除；返回保存后的全部设置。"""
        self._store.set_setting(key, value)
        if key == "coding_max_running":
            self._sync_coding_limits()
        return {"settings": self._public_settings()}

    @_endpoint()
    def list_projects(self, include_archived: bool = False) -> Dict[str, Any]:
        projects = self._store.list_projects(include_archived=bool(include_archived))
        return {"projects": [_project_json(p) for p in projects]}

    @_endpoint()
    def projects_overview(self, include_archived: bool = False) -> Dict[str, Any]:
        """一次返回「总览」页要的全部数据：每个项目的摘要 + 所有进行中的工单。

        每个项目附带工单状态分布、完成百分比、当前阶段（截止日最近的迭代）、
        截止日期（MM-DD）与下一条待办工单；active_items 是进行中类别（role=in_progress）
        的工单，按截止期从近到远排，没有截止期的排在最后。都是库里的真实数据，不做推测。
        """
        projects = self._store.list_projects(include_archived=bool(include_archived))
        result = []
        active_items = []
        for project in projects:
            items = self._store.list_work_items(project.id)
            iterations = self._store.list_iterations(project.id)
            role_of = {s.key: s.role for s in self._store.list_project_statuses(project.id)}
            for item in items:
                if role_of.get(item.status) != "in_progress":
                    continue
                active_items.append({
                    "id": item.id,
                    "ref": item.ref,
                    "title": item.title,
                    "type": item.type,
                    "project_id": project.id,
                    "project_name": project.name,
                    "status": item.status,
                    "status_label": item.status_label,
                    "priority": item.priority,
                    "end_at": item.end_at,
                })
            total = len(items)
            done = sum(1 for item in items if role_of.get(item.status) == "done")
            cancelled = sum(1 for item in items if role_of.get(item.status) == "cancelled")
            todo = sum(1 for item in items if role_of.get(item.status) == "todo")
            in_progress = sum(1 for item in items if role_of.get(item.status) == "in_progress")
            dated = [it for it in iterations if it.end_at]
            current_iteration = max(dated, key=lambda it: it.end_at) if dated else (
                iterations[-1] if iterations else None
            )
            deadlines = [it.end_at for it in dated]
            deadlines += [
                item.end_at for item in items
                if role_of.get(item.status) in ("todo", "in_progress") and item.end_at
            ]
            deadline = max(deadlines)[5:] if deadlines else ""
            # list_work_items 默认按「进行中 → 待开始 → 已完成 → 已取消 → 自定义」排序
            next_item = (
                items[0]
                if items and role_of.get(items[0].status) in ("todo", "in_progress")
                else None
            )
            result.append(_project_json(
                project,
                total=total,
                done=done,
                cancelled=cancelled,
                todo=todo,
                in_progress=in_progress,
                open=total - done - cancelled,
                percent=round(done * 100 / total) if total else 0,
                iteration=_iteration_json(current_iteration) if current_iteration else None,
                deadline=deadline,
                next_item=(
                    {"id": next_item.id, "ref": next_item.ref, "title": next_item.title,
                     "status": next_item.status, "status_label": next_item.status_label}
                    if next_item else None
                ),
            ))
        active_items.sort(key=lambda row: (
            row["end_at"] == "", row["end_at"], row["project_name"], row["ref"],
        ))
        return {"projects": result, "active_items": active_items}

    @_endpoint()
    def list_work_items(
        self,
        project_id: str,
        status: str = "all",
        priority: str = "all",
        keyword: str = "",
        type: str = "all",
        iteration_id: str = "",
    ) -> Dict[str, Any]:
        """列出一个项目下的工单。

        type 为某个类型的键时只看这一类；stats 跟着 type 统计，counts 则是项目里每种类型
        各自的总数（给标签页上的数字用），types 是全部类型定义（改了类型之后重新渲染用）。
        overall_stats 是项目内所有工单的状态分布，忽略类型与其它筛选，给顶部总览进度条用。
        iteration_id 为空串表示不过滤；传 'none' 表示只要没有归属迭代的工单。
        """
        iteration: Optional[str] = None
        if iteration_id == "none":
            iteration = ""
        elif iteration_id:
            iteration = iteration_id
        stats = self._store.item_stats(project_id, type=type)
        statuses = self._store.list_project_statuses(project_id)
        done_count = sum(stats.get(s.key, 0) for s in statuses if s.role == "done")
        items = self._store.list_work_items(
            project_id, status=status, priority=priority, keyword=keyword, type=type,
            iteration_id=iteration,
        )
        return {
            "project": _project_json(
                self._store.get_project(project_id),
                total=sum(stats.values()),
                done=done_count,
            ),
            "items": [_item_json(item) for item in items],
            "stats": stats,
            "overall_stats": self._store.item_stats(project_id),
            "counts": self._store.type_counts(project_id),
            "types": [_type_json(item_type) for item_type in self._store.list_item_types()],
            "statuses": [_status_json(s) for s in statuses],
        }

    @_endpoint()
    def build_prompt(self, item_id: str) -> Dict[str, Any]:
        project, item = self._pair(item_id)
        return {"ref": item.ref, "content": export.item_prompt(project, item)}

    # ── 项目级 AI 提示词池（{{变量}} 渲染） ─────────────────

    def _resolve_item_prompt(self, project_id: str, item) -> tuple:
        """工单最终生效的提示词：选用的模板优先，否则按工单类型回退内置默认，再否则第一条。"""
        template_id = (getattr(item, "prompt_template_id", "") or "").strip()
        if template_id:
            template = self._store.get_prompt_template(template_id)
            if template is not None and template["project_id"] == project_id:
                return template["content"], "template"
        templates = self._store.list_prompt_templates(project_id)
        want = {"requirement": "需求默认", "bug": "缺陷默认"}.get(getattr(item, "type", ""))
        if want:
            for template in templates:
                if template["name"] == want:
                    return template["content"], "builtin"
        if templates:
            return templates[0]["content"], "builtin"
        return export.DEFAULT_PROMPT_TEMPLATE, "default"

    @_endpoint()
    def list_prompt_templates(self, project_id: str) -> Dict[str, Any]:
        """项目下所有 AI 提示词（内置默认 + 自定义）+ 落盘目录信息 + 可用的内置变量。"""
        project = self._store.get_project(project_id)
        return {
            "templates": self._store.list_prompt_templates(project_id),
            "prompt_path": getattr(project, "prompt_path", "") or "",
            "paths": list(project.paths),
            "has_path": bool((project.path or "").strip() or (getattr(project, "prompt_path", "") or "").strip()),
            "variables": [{"name": name, "hint": hint} for name, hint in export.PROMPT_VARIABLES],
        }

    @_endpoint()
    def list_global_prompts(self) -> Dict[str, Any]:
        """全局默认提示词（需求默认 / 缺陷默认），无项目时在侧栏管理；新建项目时套用。"""
        return {
            "templates": self._store.list_global_prompt_templates(),
            "variables": [{"name": name, "hint": hint} for name, hint in export.PROMPT_VARIABLES],
        }

    @_endpoint()
    def save_global_prompt(self, key: str, content: str = "") -> Dict[str, Any]:
        """改全局默认提示词的正文（只允许内置两条，新建项目时套用）。"""
        template = self._store.save_global_prompt_template(key, content)
        return {"template": template}

    @_endpoint()
    def save_prompt_template(
        self, project_id: str, template_id: str = "", name: str = "", content: str = "",
    ) -> Dict[str, Any]:
        """新建或更新一条 AI 提示词；名称在项目内唯一，内置提示词不可删但内容可改。"""
        template = self._store.save_prompt_template(project_id, template_id, name, content)
        return {"template": template}

    @_endpoint()
    def delete_prompt_template(self, template_id: str) -> Dict[str, Any]:
        """删掉一条自定义提示词；内置提示词不允许删除。引用它的工单回退到按类型默认。"""
        self._store.delete_prompt_template(template_id)
        return {}

    @_endpoint()
    def set_item_prompt_template(self, item_id: str, template_id: str = "") -> Dict[str, Any]:
        """设置工单选用的提示词；空即恢复按类型默认。"""
        self._store.set_item_prompt_template(item_id, template_id)
        return {}

    @_endpoint(validation_field="path")
    def save_project_prompt_path(self, project_id: str, path: str = "") -> Dict[str, Any]:
        """选择提示词落盘用哪个项目文件夹（多文件夹时）；空串回到默认（第一个）。"""
        value = self._store.set_project_prompt_path(project_id, path)
        return {"prompt_path": value, "paths": self._store.list_project_paths(project_id)}

    @_endpoint()
    def get_project_variables(self, project_id: str) -> Dict[str, Any]:
        """读取项目级自定义变量（行式，含备注）：整个项目共用一套，所有提示词都能用。"""
        return {"variables": self._store.list_project_variables(project_id)}

    @_endpoint()
    def save_project_variables(
        self, project_id: str, variables: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """整组保存项目级自定义变量（每个变量含 变量名 / 值 / 备注）。"""
        if not isinstance(variables, list):
            raise ValidationError("自定义变量必须是一组 key/value/remark", field="variables")
        data = self._store.save_project_variables(project_id, variables)
        return {"variables": data}

    @_endpoint()
    def preview_item_prompt(
        self, item_id: str, template: str = "",
        custom_variables: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """用一条工单渲染提示词得到预览；template 为空时按该工单解析生效的提示词。

        custom_variables 传了就用它（实时预览草稿变量），否则用已保存的项目级变量。
        """
        project, item = self._pair(item_id)
        if isinstance(template, str) and template.strip():
            content = template
        else:
            content, _source = self._resolve_item_prompt(project.id, item)
        if isinstance(custom_variables, dict):
            extra = custom_variables
        else:
            extra = self._store.get_project_variables(project.id)
        return {"content": export.render_prompt(content, project, item, extra), "ref": item.ref, "title": item.title}

    @_endpoint()
    def export_work_item(self, item_id: str) -> Dict[str, Any]:
        project, item = self._pair(item_id)
        filename = safe_filename(f"{item.ref}-{item.title}.md")
        return {"filename": filename, "content": export.item_markdown(project, item)}

    @_endpoint()
    def export_project(self, project_id: str) -> Dict[str, Any]:
        """整个项目的文档：每种类型一份清单和详情；一条工单都没有时也留下第一类的空清单。"""
        project = self._store.get_project(project_id)
        item_types = self._store.list_item_types()
        sections = []
        for item_type in item_types:
            items = self._store.list_work_items(project_id, type=item_type.key)
            if items:
                sections.append(
                    (item_type, items, self._store.item_stats(project_id, type=item_type.key))
                )
        if not sections and item_types:
            first = item_types[0]
            sections = [(first, [], self._store.item_stats(project_id, type=first.key))]
        return {
            "filename": safe_filename(f"{project.name}-工单文档.md"),
            "content": export.project_markdown(
                project, sections, self._store.list_project_statuses(project_id)
            ),
        }

    # ── 闭环：关联用例、验收命令、交接包、运行记录 ──────────────

    def _handoff_cases(self, item_id: str) -> list:
        """工单覆盖用例的交接包负载：编号、标题、状态与结构化步骤。"""
        payload = []
        for case in self._store.list_work_item_cases(item_id):
            full = self._store.get_test_case(case.case_id)
            payload.append({
                "ref": case.case_ref,
                "title": case.case_title,
                "status": case.case_status,
                "status_label": case.case_status_label,
                "priority": case.case_priority,
                "priority_label": case.case_priority_label,
                "steps": [
                    {"position": step.position, "action": step.action, "expected": step.expected}
                    for step in full.steps
                ],
            })
        return payload

    @_endpoint()
    def list_work_item_cases(self, item_id: str) -> Dict[str, Any]:
        """工单覆盖的用例（含步骤），用例侧反向查询走 list_case_work_items。"""
        return {"cases": self._handoff_cases(item_id)}

    @_endpoint()
    def list_case_work_items(self, case_id: str) -> Dict[str, Any]:
        """用例被哪些工单当作覆盖用例。"""
        items = self._store.list_case_work_items(case_id)
        return {"items": [_item_json(item) for item in items]}

    @_endpoint()
    def link_work_item_case(self, item_id: str, case_id: str) -> Dict[str, Any]:
        linked = self._store.link_work_item_case(item_id, case_id)
        return {
            "case": asdict(linked),
            "cases": self._handoff_cases(item_id),
        }

    @_endpoint()
    def unlink_work_item_case(self, item_id: str, case_id: str) -> Dict[str, Any]:
        self._store.unlink_work_item_case(item_id, case_id)
        return {"cases": self._handoff_cases(item_id)}

    @_endpoint()
    def get_item_verification(self, item_id: str) -> Dict[str, Any]:
        """工单的验收命令配置；没配置过时 command 为空串。"""
        return {"verification": _verification_json(self._store.get_item_verification(item_id))}

    @_endpoint()
    def save_item_verification(self, item_id: str, data: dict) -> Dict[str, Any]:
        """保存验收命令配置；command 为空即未配置。last_result / last_run_at 由执行层回填。"""
        fields: Dict[str, Any] = {}
        if not isinstance(data, dict):
            raise ValidationError("提交的数据格式不正确")
        if "command" in data:
            if not isinstance(data["command"], str):
                raise ValidationError("验收命令必须是文本", field="command")
            fields["command"] = data["command"]
        if "runner" in data:
            if not isinstance(data["runner"], str):
                raise ValidationError("运行器来源必须是文本", field="runner")
            fields["runner"] = data["runner"]
        if "auto_run" in data:
            if not isinstance(data["auto_run"], bool):
                raise ValidationError("自动执行必须是开关值", field="auto_run")
            fields["auto_run"] = data["auto_run"]
        verification = self._store.save_item_verification(item_id, **fields)
        return {"verification": _verification_json(verification)}

    def _execute_verification(
        self, item_id: str, path: str = "", trigger: str = "manual"
    ) -> Dict[str, Any]:
        """执行验收命令并留下运行记录；手动触发与编码任务结束自动触发共用这一处。"""
        project, _item = self._pair(item_id)
        verification = self._store.get_item_verification(item_id)
        command = verification.command.strip()
        if not command:
            return _fail("还没有配置验收命令", kind="validation", field="command")
        workdir = self._choose_path(project, path) or None
        started = time.monotonic()
        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=workdir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_VERIFY_TIMEOUT,
            )
            result = "passed" if completed.returncode == 0 else "failed"
            exit_code = completed.returncode
            output = (completed.stdout or "") + (
                ("\n" + completed.stderr) if completed.stderr else ""
            )
        except subprocess.TimeoutExpired as exc:
            result = "timeout"
            exit_code = -1
            partial = exc.stdout if isinstance(exc.stdout, str) else ""
            output = (partial or "") + f"\n验收命令超过 {_VERIFY_TIMEOUT} 秒未结束，已中止"
        except OSError as exc:
            return _fail(f"验收命令无法执行：{exc}", kind="error")
        elapsed_ms = int((time.monotonic() - started) * 1000)
        snapshot = output[-4000:]
        runner = verification.runner or ("项目目录" if workdir else "当前目录")
        self._store.save_item_verification(
            item_id,
            runner=runner,
            last_result=result,
            last_run_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        run = self._store.append_item_run(
            item_id, "verify", snapshot=snapshot, result=result,
            elapsed_ms=elapsed_ms, trigger=trigger,
        )
        return {
            "result": result,
            "result_label": VERIFICATION_RESULT_LABELS.get(result, result),
            "exit_code": exit_code,
            "elapsed_ms": elapsed_ms,
            "output": snapshot,
            "run": _item_run_json(run),
            "verification": _verification_json(self._store.get_item_verification(item_id)),
        }

    @_endpoint()
    def verify_item(self, item_id: str, path: str = "") -> Dict[str, Any]:
        """执行工单的验收命令：结果、耗时与输出摘要记入运行记录，不自动改工单状态。

        path 指定在哪个项目文件夹里执行（多文件夹时由用户选）；为空用默认路径。
        """
        return self._execute_verification(item_id, path, trigger="manual")

    def _on_coding_task_succeeded(self, task) -> None:
        """编码任务成功结束后的可选联动：工单开启了自动验收且配置了命令时，在任务目录后台执行。

        仅在 succeeded 时由任务管理器调用；后台线程运行，异常一律吞掉，绝不影响任务收尾与排队。
        """
        try:
            verification = self._store.get_item_verification(task.item_id)
        except Exception:
            return
        if not verification.auto_run or not verification.command.strip():
            return

        def run() -> None:
            try:
                self._execute_verification(task.item_id, task.norm_path, trigger="auto")
            except Exception:
                pass

        threading.Thread(target=run, name="coding-auto-verify", daemon=True).start()

    @_endpoint()
    def build_handoff(self, item_id: str, format: str = "markdown") -> Dict[str, Any]:
        """结构化交接包：工单正文 + 覆盖用例 + 关联资料 + 项目路径 + 验收命令 + 回填清单。

        format 为 markdown / json；导出即追加一条 handoff 运行记录，既有 build_prompt 入口不受影响。
        """
        project, item = self._pair(item_id)
        files = [
            {
                "vpath": entry["vpath"],
                "path": entry["path"],
                "missing": entry["missing"],
            }
            for entry in (_file_json(row) for row in self._store.list_project_files(project.id))
        ]
        verification = self._store.get_item_verification(item_id)
        payload = {
            "project_path": project.path,
            "cases": self._handoff_cases(item_id),
            "files": files,
            "verification": {
                "command": verification.command,
                "runner": verification.runner,
                "last_result": verification.last_result,
                "last_result_label": verification.last_result_label,
                "last_run_at": verification.last_run_at,
            },
        }
        want_json = format.strip().lower() == "json"
        if want_json:
            content: Any = export.handoff_json(project, item, payload)
            snapshot = (content.get("ref") or item.ref) + " · json 交接包"
        else:
            content = export.handoff_markdown(project, item, payload)
            snapshot = content
        run = self._store.append_item_run(item_id, "handoff", snapshot=snapshot, result="")
        return {
            "ref": item.ref,
            "format": "json" if want_json else "markdown",
            "content": content,
            "filename": safe_filename(f"{item.ref}-交接包.{'json' if want_json else 'md'}"),
            "run": _item_run_json(run),
        }

    @_endpoint()
    def list_item_runs(self, item_id: str) -> Dict[str, Any]:
        """工单的运行记录时间线（只读，按时间倒序）。"""
        return {
            "runs": [_item_run_json(run) for run in self._store.list_item_runs(item_id)]
        }

    @_endpoint()
    def check_item_gate(self, item_id: str) -> Dict[str, Any]:
        """完成前的验收门禁：列出未通过的用例 / 验收命令、Spec 阶段门禁，以及仍在排队或执行的编码任务。"""
        self._pair(item_id)  # 不存在会抛 NotFoundError
        item = self._store.get_work_item(item_id)
        blockers = []
        # Spec 门禁：工单还在需求/设计/计划阶段时不能完成
        if item.spec_phase in ("requirements", "design", "plan"):
            blockers.append({
                "kind": "spec_phase",
                "ref": "Spec 阶段",
                "title": f"当前阶段：{item.spec_phase_label}，需先完成 Spec 流程",
                "state": item.spec_phase,
                "state_label": item.spec_phase_label,
            })
        for case in self._store.list_work_item_cases(item_id):
            run = self._store.latest_case_run(case.case_id)
            state = run.result if run is not None else "untested"
            if state != "passed":
                blockers.append({
                    "kind": "case",
                    "ref": case.case_ref,
                    "title": case.case_title,
                    "state": state,
                    "state_label": TEST_RESULT_LABELS.get(state, state),
                })
        verification = self._store.get_item_verification(item_id)
        if verification.command and verification.last_result != "passed":
            state = verification.last_result or "untested"
            blockers.append({
                "kind": "verify",
                "ref": "验收命令",
                "title": verification.command,
                "state": state,
                "state_label": verification.last_result_label,
            })
        active = self._store.active_coding_task(item_id)
        if active is not None:
            blockers.append({
                "kind": "coding_task",
                "ref": "编码任务",
                "title": f"{active.tool_key} · 第 {active.attempt} 次",
                "state": active.status,
                "state_label": active.status_label,
                "task_id": active.id,
            })
        return {"blocked": bool(blockers), "blockers": blockers}

    # ── Spec 分阶段 ──────────────────────────────────────────

    @_endpoint()
    def get_spec_phases(self, item_id: str) -> Dict[str, Any]:
        """取一条工单的所有 Spec 阶段文档（requirements / design / plan）。"""
        self._pair(item_id)
        phases = self._store.get_spec_phases(item_id)
        item = self._store.get_work_item(item_id)
        return {
            "phases": phases,
            "current_phase": item.spec_phase,
            "current_phase_label": item.spec_phase_label,
        }

    @_endpoint(validation_field="phase")
    def save_spec_phase(self, item_id: str, phase: str, content: str = "") -> Dict[str, Any]:
        """保存或更新一条阶段文档正文。"""
        self._pair(item_id)
        result = self._store.save_spec_phase(item_id, phase, content)
        return {"phase": result}

    @_endpoint(validation_field="phase")
    def approve_spec_phase(self, item_id: str, phase: str) -> Dict[str, Any]:
        """批准一个阶段并自动推进到下一阶段。"""
        self._pair(item_id)
        item = self._store.approve_spec_phase(item_id, phase)
        return {"item": _item_json(item)}

    @_endpoint(validation_field="spec_phase")
    def set_work_item_spec_phase(self, item_id: str, spec_phase: str) -> Dict[str, Any]:
        """直接设置工单的 Spec 阶段（切换 Spec 模式 / 快速模式）。"""
        self._pair(item_id)
        item = self._store.set_spec_phase(item_id, spec_phase)
        return {"item": _item_json(item)}

    # ── 迭代（P1-R01） ──────────────────────────────────────

    @_endpoint(validation_field="name")
    def save_iteration(self, project_id: str, data: dict) -> Dict[str, Any]:
        """新建或修改一个时间盒。带 id 是修改，否则新建。"""
        fields = _fields(data, ITERATION_FIELDS)
        iteration_id = fields.pop("id", "")
        if iteration_id:
            iteration = self._store.update_iteration(iteration_id, **fields)
            return {"iteration": _iteration_json(iteration), "created": False}
        iteration = self._store.create_iteration(
            project_id,
            fields.get("name", ""),
            kind=fields.get("kind", "iteration"),
            start_at=fields.get("start_at", ""),
            end_at=fields.get("end_at", ""),
            description=fields.get("description", ""),
        )
        return {"iteration": _iteration_json(iteration), "created": True}

    @_endpoint()
    def list_iterations(self, project_id: str) -> Dict[str, Any]:
        return {"iterations": [_iteration_json(it) for it in self._store.list_iterations(project_id)]}

    @_endpoint()
    def delete_iteration(self, iteration_id: str) -> Dict[str, Any]:
        self._store.delete_iteration(iteration_id)
        return {}

    # ── 工单关系（P1-R03） ──────────────────────────────────

    @_endpoint()
    def list_item_links(self, item_id: str) -> Dict[str, Any]:
        links = self._store.list_item_links(item_id)
        return {
            "outgoing": [_link_json(link) for link in links["outgoing"]],
            "incoming": [_link_json(link) for link in links["incoming"]],
        }

    @_endpoint(validation_field="relation")
    def save_item_link(self, project_id: str, from_item_id: str, to_item_id: str, relation: str = "blocks") -> Dict[str, Any]:
        link = self._store.create_item_link(project_id, from_item_id, to_item_id, relation)
        return {"link": _link_json(link)}

    @_endpoint()
    def delete_item_link(self, link_id: str) -> Dict[str, Any]:
        self._store.delete_item_link(link_id)
        return {}

    # ── 活动流（P1-R04） ────────────────────────────────────

    @_endpoint()
    def list_activities(self, item_id: str) -> Dict[str, Any]:
        return {"activities": [_activity_json(a) for a in self._store.list_activities(item_id)]}

    # ── 项目 ────────────────────────────────────────────────

    @_endpoint(validation_field="name")
    def save_project(self, data: dict) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("提交的数据格式不正确")
        fields = _fields(data, PROJECT_FIELDS)
        project_id = fields.pop("id", "")
        # 多文件夹路径：前端传 paths 数组（有序）；只传单个 path 时收敛为一条；
        # 两者都没传（比如归档/恢复只改 status）时不动已有路径，避免把路径清空。
        if "paths" in data:
            raw_paths = data.get("paths")
            if not isinstance(raw_paths, (list, tuple)):
                raise ValidationError("项目路径必须是一组文件夹", field="paths")
            path_list: Optional[list] = list(raw_paths)
        elif "path" in data:
            single = fields.get("path", "")
            path_list = [single] if single.strip() else []
        else:
            path_list = None
        fields.pop("path", None)  # 路径统一交给 paths 处理，避免与 list 冲突
        if project_id:
            if path_list is None:
                project = self._store.update_project(project_id, **fields)
            else:
                project = self._store.update_project(project_id, paths=path_list, **fields)
            return {"project": _project_json(project), "created": False}
        project = self._store.create_project(
            fields.get("name", ""),
            description=fields.get("description", ""),
            status=fields.get("status", "active"),
            paths=path_list or [],
        )
        return {"project": _project_json(project), "created": True}

    @_endpoint()
    def delete_project(self, project_id: str) -> Dict[str, Any]:
        active = self._store.list_coding_tasks(
            project_id=project_id, active_only=True, limit=1000
        )
        if active:
            return _fail(
                f"这个项目还有 {len(active)} 个执行中或排队中的编码任务，"
                "请先在后台任务列表停止它们，再删除项目",
                kind="coding_active",
            )
        self._store.delete_project(project_id)
        return {}

    @_endpoint()
    def list_project_paths(self, project_id: str) -> Dict[str, Any]:
        """项目的全部文件夹路径（有序，第一条为默认）。"""
        return {"paths": self._store.list_project_paths(project_id)}

    def _choose_path(self, project: Project, override: str = "") -> str:
        """决定一次需要目录的操作该用哪个文件夹：override 必须在项目路径列表内，否则用默认（第一个）。

        多文件夹时前端会先让用户选一个再传进来；这里做二次校验，避免把任意路径塞给后端。
        两侧统一按 normalize_workspace_path 规范化后比较：尾部斜杠、相对路径、
        盘符大小写写法不同也认作同一个文件夹。
        """
        available = list(getattr(project, "paths", []) or [])
        default = (project.path or "").strip()
        if default and not available:
            available = [default]
        chosen = (override or "").strip()
        if not chosen:
            return default or (available[0] if available else "")
        chosen_key = normalize_workspace_path(chosen)
        for path in available:
            if normalize_workspace_path(path) == chosen_key:
                return path
        if default and normalize_workspace_path(default) == chosen_key:
            return default
        raise ValidationError("选择的文件夹不属于这个项目", field="path")

    # ── 工单类型 ────────────────────────────────────────────

    @_endpoint()
    def list_item_types(self) -> Dict[str, Any]:
        """全部工单类型（内置的需求、缺陷 + 自定义类型），按显示顺序。"""
        return {"types": [_type_json(t) for t in self._store.list_item_types()]}

    @_endpoint(validation_field="name")
    def save_item_type(self, data: dict) -> Dict[str, Any]:
        """新建或修改一个工单类型。带 key 是修改，否则新建；返回最新的全部类型。"""
        fields = _fields(data, ITEM_TYPE_FIELDS)
        key = fields.pop("key", "")
        if key:
            item_type = self._store.update_item_type(key, **fields)
            created = False
        else:
            item_type = self._store.create_item_type(
                fields.get("name", ""),
                prefix=fields.get("prefix", ""),
                detail_title=fields.get("detail_title", ""),
                extra_title=fields.get("extra_title", ""),
                color=fields.get("color", ""),
            )
            created = True
        return {
            "type": _type_json(item_type),
            "created": created,
            "types": [_type_json(t) for t in self._store.list_item_types()],
        }

    @_endpoint(validation_field="key")
    def delete_item_type(self, key: str) -> Dict[str, Any]:
        """删除一个自定义类型（内置的、还有工单的、最后一个都删不掉）。"""
        self._store.delete_item_type(key)
        return {"types": [_type_json(t) for t in self._store.list_item_types()]}

    # ── 项目状态配置 ─────────────────────────────────────────

    @_endpoint()
    def list_project_statuses(self, project_id: str) -> Dict[str, Any]:
        """项目的工单状态配置，按显示顺序。"""
        statuses = self._store.list_project_statuses(project_id)
        return {"statuses": [_status_json(s) for s in statuses]}

    @_endpoint(validation_field="label")
    def save_project_status(self, project_id: str, data: dict) -> Dict[str, Any]:
        """新建或修改项目状态。带 key 是修改（改名/自定义状态改类别），否则新建自定义状态。"""
        fields = _fields(data, ITEM_STATUS_FIELDS)
        key = fields.pop("key", "")
        if key:
            status = self._store.update_project_status(project_id, key, **fields)
            created = False
        else:
            status = self._store.create_project_status(
                project_id, fields.get("label", ""), role=fields.get("role", "todo")
            )
            created = True
        return {
            "status": _status_json(status),
            "created": created,
            "statuses": [_status_json(s) for s in self._store.list_project_statuses(project_id)],
        }

    @_endpoint(validation_field="key")
    def delete_project_status(self, project_id: str, key: str) -> Dict[str, Any]:
        """删除一个自定义状态（内置的、有工单的、同类最后一个都删不掉）。"""
        self._store.delete_project_status(project_id, key)
        return {"statuses": [_status_json(s) for s in self._store.list_project_statuses(project_id)]}

    @_endpoint(validation_field="keys")
    def reorder_project_statuses(self, project_id: str, keys: list) -> Dict[str, Any]:
        """按给定的 key 顺序重排全部状态。"""
        statuses = self._store.reorder_project_statuses(project_id, keys)
        return {"statuses": [_status_json(s) for s in statuses]}

    # ── 工单 ────────────────────────────────────────────────

    @_endpoint(validation_field="title")
    def save_work_item(self, project_id: str, data: dict) -> Dict[str, Any]:
        """新建或修改一条工单。带 id 是修改，否则新建；type 只在新建时生效。"""
        fields = _fields(data, WORK_ITEM_FIELDS)
        item_id = fields.pop("id", "")
        if item_id:
            fields.pop("type", None)
            item = self._store.update_work_item(item_id, **fields)
            return {"item": _item_json(item), "created": False}
        item = self._store.create_work_item(
            project_id,
            fields.get("title", ""),
            description=fields.get("description", ""),
            outcome=fields.get("outcome", ""),
            status=fields.get("status", ""),
            priority=fields.get("priority", "medium"),
            start_at=fields.get("start_at", ""),
            end_at=fields.get("end_at", ""),
            type=fields.get("type") or "requirement",
            iteration_id=fields.get("iteration_id", ""),
            parent_id=fields.get("parent_id", ""),
            spec_phase=fields.get("spec_phase", "requirements"),
        )
        return {"item": _item_json(item), "created": True}

    @_endpoint(validation_field="status")
    def set_work_item_status(self, item_id: str, status: str) -> Dict[str, Any]:
        item = self._store.update_work_item(item_id, status=status)
        return {"item": _item_json(item)}

    @_endpoint()
    def delete_work_item(self, item_id: str) -> Dict[str, Any]:
        if self._store.active_coding_task(item_id) is not None:
            return _fail(
                "这条工单还有执行中或排队中的编码任务，请先在后台任务列表停止它，再删除工单",
                kind="coding_active",
            )
        self._store.delete_work_item(item_id)
        return {}

    @_endpoint()
    def list_deleted_work_items(self, project_id: str) -> Dict[str, Any]:
        """项目回收站里的工单（已软删除），按删除时间倒序。"""
        items = self._store.list_deleted_work_items(project_id)
        return {"items": [_item_json(item) for item in items]}

    @_endpoint()
    def restore_work_item(self, item_id: str) -> Dict[str, Any]:
        """把回收站里的工单恢复到工单列表。"""
        item = self._store.restore_work_item(item_id)
        return {"item": _item_json(item)}

    @_endpoint()
    def purge_work_item(self, item_id: str) -> Dict[str, Any]:
        """彻底删除一条工单（不可恢复）。"""
        if self._store.active_coding_task(item_id) is not None:
            return _fail(
                "这条工单还有执行中或排队中的编码任务，请先在后台任务列表停止它，再彻底删除",
                kind="coding_active",
            )
        self._store.purge_work_item(item_id)
        return {}

    # ── 工单参考文档（资料本体在项目级资料管理里） ──────────────

    @_endpoint()
    def list_item_files(self, item_id: str) -> Dict[str, Any]:
        """工单关联的参考文档，按虚拟路径排序。"""
        files = self._store.list_work_item_files(item_id)
        return {"files": [_file_json(file) for file in files]}

    @_endpoint(validation_field="paths")
    def attach_item_files(self, project_id: str, item_id: str, paths: list) -> Dict[str, Any]:
        """把选中的本机文件登记进项目资料（已登记过直接复用），并挂到工单上作参考文档。

        虚拟路径统一落在 参考文档/<工单编号>/ 下；同名不同路径的文件自动加序号。
        """
        if not isinstance(paths, (list, tuple)) or not paths:
            raise ValidationError("请先选择要关联的文件", field="paths")
        item = self._store.get_work_item(item_id)
        if item.project_id != project_id:
            raise ValidationError("工单不属于这个项目", field="paths")
        added, skipped = [], []
        for raw in paths:
            if not isinstance(raw, str) or not raw.strip():
                skipped.append({"path": str(raw), "reason": "路径格式不正确"})
                continue
            real = Path(raw).expanduser().resolve()
            if not real.is_file():
                skipped.append({"path": str(real), "reason": "找不到文件"})
                continue
            file = self._store.find_project_file_by_path(project_id, real)
            if file is None:
                try:
                    size = real.stat().st_size
                except OSError:
                    size = 0
                base = _join_vpath(_join_vpath("参考文档", item.ref), real.name)
                vpath, attempt = base, 2
                while file is None:
                    try:
                        file = self._store.create_project_file(
                            project_id, str(real), vpath, size=size
                        )
                    except ValidationError as exc:
                        if exc.field != "vpath" or attempt > 50:
                            skipped.append({"path": str(real), "reason": str(exc)})
                            break
                        stem, dot, suffix = base.rpartition(".")
                        vpath = f"{stem}-{attempt}{dot}{suffix}" if dot else f"{base}-{attempt}"
                        attempt += 1
                if file is None:
                    continue
            self._store.link_work_item_file(item_id, file.id)
            added.append(_file_json(file))
        return {
            "files": [_file_json(f) for f in self._store.list_work_item_files(item_id)],
            "added": len(added),
            "skipped": skipped,
        }

    @_endpoint()
    def detach_item_file(self, item_id: str, file_id: str) -> Dict[str, Any]:
        """解除工单与一份参考文档的关联；不动资料登记与本机文件。"""
        self._store.unlink_work_item_file(item_id, file_id)
        return {"files": [_file_json(f) for f in self._store.list_work_item_files(item_id)]}

    # ── 测试用例 ────────────────────────────────────────────

    @_endpoint()
    def list_test_cases(
        self, project_id: str, status: str = "all", keyword: str = ""
    ) -> Dict[str, Any]:
        cases = self._store.list_test_cases(project_id, status=status, keyword=keyword)
        return {
            "cases": [_case_json(case) for case in cases],
            "counts": self._store.test_case_counts(project_id),
        }

    @_endpoint(validation_field="title")
    def save_test_case(self, project_id: str, data: dict) -> Dict[str, Any]:
        """新建或修改一条用例。带 id 是修改；steps 传了就整组替换，没传就不动。"""
        fields = _fields(data, TEST_CASE_FIELDS)
        case_id = fields.pop("id", "")
        steps = _steps_payload(data)
        if case_id:
            case = self._store.update_test_case(case_id, steps=steps, **fields)
            return {"case": _case_json(case), "created": False}
        case = self._store.create_test_case(
            project_id,
            fields.get("title", ""),
            precondition=fields.get("precondition", ""),
            priority=fields.get("priority", "medium"),
            status=fields.get("status", "ready"),
            steps=steps,
        )
        return {"case": _case_json(case), "created": True}

    @_endpoint()
    def delete_test_case(self, case_id: str) -> Dict[str, Any]:
        self._store.delete_test_case(case_id)
        return {}

    @_endpoint()
    def export_test_cases(self, project_id: str) -> Dict[str, Any]:
        project = self._store.get_project(project_id)
        cases = self._store.list_test_cases(project_id)
        return {
            "filename": safe_filename(f"{project.name}-测试用例.md"),
            "content": export.test_cases_markdown(project, cases),
        }

    # ── 测试计划与执行 ──────────────────────────────────────

    @_endpoint()
    def list_test_plans(self, project_id: str) -> Dict[str, Any]:
        plans = self._store.list_test_plans(project_id)
        return {"plans": [_plan_json(plan) for plan in plans]}

    @_endpoint(validation_field="name")
    def save_test_plan(self, project_id: str, data: dict) -> Dict[str, Any]:
        """新建或修改计划。带 id 是修改；case_ids 传了就整体替换勾选的用例。"""
        fields = _fields(data, TEST_PLAN_FIELDS)
        plan_id = fields.pop("id", "")
        case_ids = _case_ids_payload(data)
        if plan_id:
            plan = self._store.update_test_plan(plan_id, **fields)
            if case_ids is not None:
                self._store.set_plan_cases(plan_id, case_ids)
                plan = self._store.get_test_plan(plan_id)
            return {"plan": _plan_json(plan), "created": False}
        plan = self._store.create_test_plan(
            project_id,
            fields.get("name", ""),
            description=fields.get("description", ""),
            status=fields.get("status", "pending"),
            start_at=fields.get("start_at", ""),
            end_at=fields.get("end_at", ""),
            case_ids=case_ids or [],
        )
        return {"plan": _plan_json(plan), "created": True}

    @_endpoint()
    def delete_test_plan(self, plan_id: str) -> Dict[str, Any]:
        self._store.delete_test_plan(plan_id)
        return {}

    @_endpoint()
    def set_plan_cases(self, plan_id: str, case_ids: list) -> Dict[str, Any]:
        """整体替换计划里的用例；留下的用例保留原有执行结果。"""
        for case_id in case_ids or []:
            if not isinstance(case_id, str):
                raise ValidationError("用例清单格式不正确", field="case_ids")
        runs = self._store.set_plan_cases(plan_id, case_ids or [])
        return {
            "plan": _plan_json(self._store.get_test_plan(plan_id)),
            "runs": [_run_json(run) for run in runs],
        }

    @_endpoint()
    def list_test_runs(self, plan_id: str) -> Dict[str, Any]:
        """一个计划的执行清单 + 进度，详情面板一次拿全。"""
        plan = self._store.get_test_plan(plan_id)
        runs = self._store.list_test_runs(plan_id)
        return {
            "plan": _plan_json(plan),
            "runs": [_run_json(run) for run in runs],
            "progress": self._store.plan_progress(plan_id),
        }

    @_endpoint(validation_field="result")
    def set_test_run(
        self, plan_id: str, case_id: str, result: str, note: Optional[str] = None
    ) -> Dict[str, Any]:
        """记一条执行结果；note 不传就保留原来的备注。"""
        run = self._store.set_test_run(plan_id, case_id, result, note)
        return {"run": _run_json(run), "progress": self._store.plan_progress(plan_id)}

    @_endpoint(validation_field="title")
    def create_bug_from_run(
        self, plan_id: str, case_id: str, title: str = "", description: str = ""
    ) -> Dict[str, Any]:
        """执行失败时一键提缺陷：在项目里建一条缺陷工单，并挂回这条执行记录。"""
        plan = self._store.get_test_plan(plan_id)
        run = self._store.get_test_run(plan_id, case_id)
        text = description.strip() or run.note or f"执行 {run.case_ref} {run.case_title} 时失败。"
        item = self._store.create_work_item(
            plan.project_id,
            title.strip() or f"{run.case_ref} {run.case_title} 执行失败",
            description=text,
            type="bug",
        )
        run = self._store.link_run_bug(plan_id, case_id, item.id)
        return {"item": _item_json(item), "run": _run_json(run)}

    @_endpoint()
    def export_test_plan(self, plan_id: str) -> Dict[str, Any]:
        plan = self._store.get_test_plan(plan_id)
        project = self._store.get_project(plan.project_id)
        runs = self._store.list_test_runs(plan_id)
        return {
            "filename": safe_filename(f"{project.name}-测试计划-{plan.name}.md"),
            "content": export.test_plan_markdown(project, plan, runs),
        }

    # ── 项目资料：本机路径引用 + 软件内虚拟相对路径 ────────────

    @_endpoint()
    def list_project_files(self, project_id: str, keyword: str = "") -> Dict[str, Any]:
        files = self._store.list_project_files(project_id, keyword)
        folders = self._store.list_project_folders(project_id, keyword)
        return {
            "files": [_file_json(file) for file in files],
            "folders": [_folder_json(folder) for folder in folders],
        }

    @_endpoint()
    def save_project_folder(self, project_id: str, path: str) -> Dict[str, Any]:
        """新建虚拟文件夹（可以是空文件夹）；祖先层级自动补齐。"""
        folder = self._store.create_project_folder(project_id, path)
        return {"folder": _folder_json(folder)}

    @_endpoint()
    def delete_project_folder(self, folder_id: str) -> Dict[str, Any]:
        """删除虚拟文件夹：连同子文件夹与其下的资料登记记录一起移除，不碰本机原文件。"""
        removed = self._store.delete_project_folder(folder_id)
        return {"removed": removed}

    def _snapshot_entries(self, paths: list, vprefix: str) -> List[tuple]:
        """把选中的文件或文件夹展开成 [(真实路径, 虚拟路径, 字节数)]；文件夹一次性递归展开。"""
        entries: List[tuple] = []
        for raw in paths:
            if not isinstance(raw, str) or not raw.strip():
                raise ValidationError("路径格式不正确", field="paths")
            real = Path(raw).expanduser().resolve()
            if real.is_dir():
                base = _join_vpath(vprefix, real.name)
                for root, dirs, files in os.walk(real):
                    dirs[:] = sorted(
                        d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS
                    )
                    relative_dir = Path(root).relative_to(real)
                    for name in sorted(files):
                        if name.startswith("."):
                            continue
                        item = Path(root) / name
                        try:
                            size = item.stat().st_size
                        except OSError:
                            size = 0
                        suffix = (relative_dir / name).as_posix() if str(relative_dir) != "." else name
                        entries.append((str(item), _join_vpath(base, suffix), size))
            elif real.is_file():
                try:
                    size = real.stat().st_size
                except OSError:
                    size = 0
                entries.append((str(real), _join_vpath(vprefix, real.name), size))
        return entries

    @_endpoint()
    def save_project_files(
        self, project_id: str, paths: list, vprefix: str = ""
    ) -> Dict[str, Any]:
        """一次性快照：登记选中的本机文件，文件夹递归展开成文件行（不复制内容、不持续同步）。"""
        if not isinstance(paths, (list, tuple)) or not paths:
            raise ValidationError("请先选择要添加的文件或文件夹", field="paths")
        self._store.get_project(project_id)  # 项目不存在直接失败，不进入逐条循环
        entries = self._snapshot_entries(paths, vprefix)
        added, skipped = [], []
        for real, vpath, size in entries:
            if len(added) + len(skipped) >= _MAX_SNAPSHOT_FILES:
                skipped.append({"path": real, "vpath": vpath, "reason": "单次最多登记 500 个文件"})
                continue
            try:
                file = self._store.create_project_file(project_id, real, vpath, size=size)
                added.append(_file_json(file))
            except (ValidationError, NotFoundError, OSError) as exc:
                skipped.append({"path": real, "vpath": vpath, "reason": str(exc)})
        return {"added": added, "skipped": skipped}

    @_endpoint()
    def save_project_file(
        self, project_id: str, path: str, vpath: str = "", note: str = ""
    ) -> Dict[str, Any]:
        """登记单个本机文件；vpath 留空时取文件名。"""
        real = Path(path).expanduser().resolve()
        try:
            size = real.stat().st_size if real.is_file() else 0
        except OSError:
            size = 0
        file = self._store.create_project_file(
            project_id, str(real), vpath or real.name, note=note, size=size
        )
        return {"file": _file_json(file)}

    @_endpoint()
    def update_project_file(self, file_id: str, data: dict) -> Dict[str, Any]:
        """修改资料的虚拟路径或备注。"""
        fields = _fields(data, PROJECT_FILE_FIELDS)
        file = self._store.update_project_file(file_id, **fields)
        return {"file": _file_json(file)}

    @_endpoint()
    def relocate_project_file(self, file_id: str, path: str) -> Dict[str, Any]:
        """原文件移动后重新定位到新路径，虚拟路径保持不变。"""
        file = self._store.relocate_project_file(file_id, path)
        return {"file": _file_json(file)}

    @_endpoint()
    def delete_project_file(self, file_id: str) -> Dict[str, Any]:
        """移除登记记录，不删除本机原文件。"""
        self._store.delete_project_file(file_id)
        return {}

    @_endpoint()
    def open_project_file(self, file_id: str) -> Dict[str, Any]:
        """用系统默认程序打开这份资料。"""
        file = self._store.get_project_file(file_id)
        real = Path(file.path)
        if not real.exists():
            return _fail(f"找不到文件：{file.path}", kind="info")
        open_directory(str(real))
        return {}

    @_endpoint()
    def open_project_file_folder(self, file_id: str) -> Dict[str, Any]:
        """在文件管理器里定位到这份资料所在的目录。"""
        file = self._store.get_project_file(file_id)
        parent = Path(file.path).parent
        if not parent.is_dir():
            return _fail(f"找不到目录：{parent}", kind="info")
        open_directory(str(parent))
        return {}

    # ── 代码测试：项目目录里已有的单元测试 ────────────────────

    def _scan_code(self, project: Project, path: str = "") -> Dict[str, Any]:
        """扫一遍项目目录，顺手缓存（运行时要用同一份映射）。"""
        root = (path or "").strip() or (project.path or "").strip()
        data = codetests.scan(root)
        self._code_scan[project.id] = data
        return data

    @_endpoint()
    def scan_code_tests(self, project_id: str, path: str = "") -> Dict[str, Any]:
        """看看项目里哪些源文件有单元测试。没填路径的项目返回引导用的标记，不报错。

        path 指定扫哪个项目文件夹（多文件夹时由用户选）；为空用默认路径。
        """
        project = self._store.get_project(project_id)
        resolved = (path or "").strip() or (project.path or "").strip()
        empty: Dict[str, Any] = {
            "has_path": bool(resolved), "exists": False, "path": resolved,
            "files": [], "untested": [], "orphans": [], "totals": {}, "error": "",
        }
        if not resolved:
            return empty
        if not Path(resolved).expanduser().is_dir():
            return {**empty, "error": "项目路径不存在，去项目设置里改一下"}
        try:
            data = self._scan_code(project, resolved)
        except codetests.CodeTestError as exc:
            return {**empty, "exists": True, "error": str(exc)}
        except OSError as exc:
            return {**empty, "exists": True, "error": f"扫不动这个目录：{exc}"}
        return {**data, "has_path": True, "exists": True, "error": ""}

    @_endpoint()
    def run_code_tests(self, project_id: str, target: str = "", path: str = "") -> Dict[str, Any]:
        """跑一个源文件的测试（target 为空 = 全项目）。结果走统一结构，失败原因放 status/message。

        path 指定在哪个项目文件夹里跑（多文件夹时由用户选）；为空用默认路径。
        """
        project = self._store.get_project(project_id)
        chosen = (path or "").strip() or (project.path or "").strip()
        if not chosen:
            return {"ok": False, "error": "项目没有填路径，先说清楚代码在哪"}
        root = Path(chosen).expanduser()
        if not root.is_dir():
            return {"ok": False, "error": "项目路径不存在，去项目设置里改一下"}

        data = self._code_scan.get(project.id)
        if data is None or data.get("root") != str(root):
            try:
                data = self._scan_code(project, chosen)
            except (codetests.CodeTestError, OSError) as exc:
                return {"ok": False, "error": str(exc)}

        wanted = target.strip().replace("\\", "/")
        if wanted:
            entry = next((item for item in data["files"] if item["path"] == wanted), None)
            tests = list(entry["test_files"]) if entry else []
            if not tests:
                # 对不上源文件的测试文件，自己就是可运行的目标
                orphan = next((item for item in data["orphans"] if item["path"] == wanted), None)
                tests = [orphan["path"]] if orphan else []
            if not tests:
                return {"ok": False, "error": "这个文件还没有对应的单元测试"}
        else:
            tests = sorted({name for item in data["files"] for name in item["test_files"]})
            tests += [item["path"] for item in data["orphans"]]
            if not tests:
                return {"ok": False, "error": "项目里没有找到 pytest / PHPUnit 的测试"}

        try:
            settings = self._store.get_settings()
            result = codetests.run(
                root, tests, timeout=codetests.DEFAULT_TIMEOUT,
                python=settings.get("python_path", ""),
                phpunit=settings.get("phpunit_path", ""),
            )
        except codetests.CodeTestError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            return {"ok": False, "error": f"跑不起来：{exc}"}
        return {"ok": True, "target": wanted, "test_files": tests, "run": result}

    @_endpoint()
    def detect_runners(self, project_id: str = "") -> Dict[str, Any]:
        """自动识别本机环境里能用的 pytest / PHPUnit（设置页「自动识别」按钮用）。

        有项目且项目路径有效时先看项目里的 .venv / venv 与 vendor/bin，再看 PATH。
        """
        base: Optional[str] = None
        if project_id:
            try:
                project = self._store.get_project(project_id)
            except NotFoundError:
                project = None
            if project is not None and (project.path or "").strip():
                base = project.path.strip()
        return codetests.probe_environment(base)

    @_endpoint()
    def check_environment(self) -> Dict[str, Any]:
        """环境监测：本机有没有装 Git、npm、openspec、Go、PHP、Java（看 PATH，并取版本号）。"""
        return {"tools": environment.probe_tools()}

    # ── 自动 vibe coding ───────────────────────────────────

    @_endpoint()
    def list_coding_tools(self, refresh: bool = False) -> Dict[str, Any]:
        """检测本机装了哪些 AI 开发命令行工具（看 PATH，并取版本号）。

        第一次检测后结果缓存在进程内，直到应用关闭；只有前端显式刷新时（refresh=True）才重新扫描。
        """
        if refresh or self._coding_tools is None:
            self._coding_tools = aicoder.probe_tools()
        return {"tools": self._coding_tools}

    @_endpoint()
    def coding_prompt(self, item_id: str) -> Dict[str, Any]:
        """给一条工单拼出默认提示词（编号 + 名称 + 功能描述 + 验收标准），供对话框预览。"""
        _project, item = self._pair(item_id)
        return {"prompt": aicoder.build_prompt(item), "ref": item.ref, "title": item.title}

    # ── 自动 vibe coding 任务（后台执行，按工单记录） ─────────

    def _coding_payload(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """把 manager 返回值里的 CodingTask 换成前端可序列化的字典。"""
        data = dict(result)
        task = data.get("task")
        if task is not None and not isinstance(task, dict):
            task = _coding_task_json(task)
            data["task"] = task
        if (
            isinstance(task, dict)
            and task.get("status") == "queued"
            and task.get("queue_position") is None
            and data.get("position")
        ):
            task["queue_position"] = data["position"]
        return data

    def _queued_positions(self) -> Dict[str, int]:
        """排队中任务 id → 位次（1 开始），按 FIFO 顺序。"""
        return {
            row.id: index + 1 for index, row in enumerate(self._store.queued_coding_tasks())
        }

    @_endpoint()
    def start_coding_task(
        self, item_id: str, tool_key: str, prompt: str = "", path: str = "",
        view_mode: str = "window",
    ) -> Dict[str, Any]:
        """在项目目录里后台启动一条编码任务，立即返回 task（含 id / status / queue_position）。

        同一工单已有排队或执行中的任务会被拒绝（kind=active，附已有 task_id）；
        同一工作区文件夹被占用时进 queued。path 为空用默认工作区。
        """
        project, item = self._pair(item_id)
        target = self._choose_path(project, path)
        text = (prompt or "").strip() or aicoder.build_prompt(item)
        if self._background:
            self._coding.start()
        # 启动前再对一次并发上限：设置可能在应用运行期间被改过
        self._sync_coding_limits()
        result = self._coding.start_task(
            item.id, tool_key, text, workspace_path=target, view_mode=view_mode
        )
        return self._coding_payload(result)

    @_endpoint()
    def list_coding_tasks(
        self, item_id: str = "", project_id: str = "", active_only: bool = False, limit: int = 50,
    ) -> Dict[str, Any]:
        """执行任务列表（新的在前）：工单详情看历史 / 总览页看排队与执行中任务。"""
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 50
        rows = self._store.list_coding_tasks(
            item_id=item_id or None, project_id=project_id or None,
            active_only=bool(active_only), limit=limit_value,
        )
        positions = self._queued_positions() if any(row.status == "queued" for row in rows) else {}
        labels: Dict[str, str] = {}
        tasks = []
        for row in rows:
            if row.item_id not in labels:
                try:
                    item = self._store.get_work_item(row.item_id)
                    labels[row.item_id] = f"{item.ref} {item.title}"
                except NotFoundError:
                    labels[row.item_id] = ""
            payload = _coding_task_json(
                row, positions.get(row.id) if row.status == "queued" else None
            )
            payload["item_label"] = labels[row.item_id]
            tasks.append(payload)
        return {"tasks": tasks}

    @_endpoint()
    def get_coding_task_log(self, task_id: str, cursor: int = 0) -> Dict[str, Any]:
        """按字节游标增量读取任务输出；cursor 传上次返回值，0 表示从头回放。"""
        try:
            cursor_value = int(cursor or 0)
        except (TypeError, ValueError):
            cursor_value = 0
        result = self._coding.read_log(task_id, cursor_value)
        if not result.get("ok"):
            return result
        payload = self._coding_payload(result)
        task = payload.get("task")
        if isinstance(task, dict) and task.get("status") == "queued":
            task["queue_position"] = self._queued_positions().get(task["id"])
        return payload

    @_endpoint()
    def write_coding_task(self, task_id: str, data: str = "") -> Dict[str, Any]:
        """把输入（确认 / 追问 / Ctrl-C）写进任务的伪终端。"""
        return self._coding.write_input(task_id, data)

    @_endpoint()
    def resize_coding_task(self, task_id: str, cols: int = 120, rows: int = 30) -> Dict[str, Any]:
        """调整任务伪终端的窗口尺寸。"""
        return self._coding.resize_task(task_id, cols, rows)

    @_endpoint()
    def minimize_coding_task(self, task_id: str) -> Dict[str, Any]:
        """最小化到后台列表：只改展示态，任务照常执行。"""
        return self._coding_payload(self._coding.minimize_task(task_id))

    @_endpoint()
    def attach_coding_task(self, task_id: str, view_mode: str = "window") -> Dict[str, Any]:
        """从后台列表点开查看：切回弹窗并接着看同一个会话的输出。"""
        return self._coding_payload(self._coding.attach_task(task_id, view_mode))

    @_endpoint()
    def cancel_coding_task(self, task_id: str) -> Dict[str, Any]:
        """取消任务：排队中直接取消；执行中先发 Ctrl-C，超时再强杀。"""
        return self._coding_payload(self._coding.cancel_task(task_id))

    @_endpoint()
    def delete_coding_task(self, task_id: str) -> Dict[str, Any]:
        """删除一条已结束的任务记录（连同日志文件）；执行中的任务不能删。"""
        return self._coding.delete_task(task_id)

    @_endpoint()
    def start_vibe_coding(self, item_id: str, tool_key: str, prompt: str = "", path: str = "") -> Dict[str, Any]:
        """旧版「外部终端窗口」启动（保留兼容）；新界面请用 start_coding_task。"""
        """在项目目录里用选中的工具、带着提示词启动开发。

        提示词为空时用默认拼好的那份；工具只能从白名单里选，命令与参数都由后端决定。
        path 指定在哪个项目文件夹里启动（多文件夹时由用户选）；为空用默认路径。
        """
        project, item = self._pair(item_id)
        target = self._choose_path(project, path)
        text = (prompt or "").strip() or aicoder.build_prompt(item)
        return aicoder.launch(tool_key, target, text)

    # ── 内嵌终端（ConPTY + xterm.js） ──────────────────────

    def _term(self, session_id: str) -> Optional["terminal.TermSession"]:
        with self._terminal_lock:
            return self._terminals.get(session_id)

    @_endpoint()
    def start_terminal(
        self, item_id: str, tool_key: str, prompt: str = "", cols: int = 120, rows: int = 30,
        path: str = "",
    ) -> Dict[str, Any]:
        """在项目目录的伪终端里启动工具，返回会话 id 供前端 xterm.js 显示与输入。

        path 指定在哪个项目文件夹里启动（多文件夹时由用户选）；为空用默认路径。
        """
        project, item = self._pair(item_id)
        path = self._choose_path(project, path)
        if not path:
            return _fail("这个项目还没有设置项目路径，点「编辑」补上。", kind="info")
        if not Path(path).expanduser().is_dir():
            return _fail(f"找不到项目目录：{path}", kind="info")
        if not terminal.available():
            return _fail("当前环境不支持内嵌终端（需要 Windows 10+ 与 pywinpty）", kind="unsupported")
        text = (prompt or "").strip() or aicoder.build_prompt(item)
        resolved = aicoder.resolve(tool_key, text)
        if not resolved["ok"]:
            return resolved
        try:
            cols_i, rows_i = int(cols) or 120, int(rows) or 30
        except (TypeError, ValueError):
            cols_i, rows_i = 120, 30
        try:
            session = terminal.spawn(resolved["argv"], Path(path).expanduser(), cols=cols_i, rows=rows_i)
        except terminal.TerminalError as exc:
            return _fail(str(exc), kind="unsupported")
        session_id = uuid.uuid4().hex
        with self._terminal_lock:
            self._terminals[session_id] = session
        return {
            "ok": True,
            "session_id": session_id,
            "title": f"{item.ref} {item.title}",
            "tool": resolved["tool"]["name"],
        }

    @_endpoint()
    def read_terminal(self, session_id: str) -> Dict[str, Any]:
        """取走会话累计的终端输出，并告知是否还活着（前端轮询调用）。"""
        session = self._term(session_id)
        if session is None:
            return _fail("终端会话已结束", kind="not_found")
        data, alive = session.drain()
        return {"ok": True, "data": data, "alive": alive}

    @_endpoint()
    def write_terminal(self, session_id: str, data: str = "") -> Dict[str, Any]:
        """把前端键盘输入写进伪终端。"""
        session = self._term(session_id)
        if session is None:
            return _fail("终端会话已结束", kind="not_found")
        if isinstance(data, str) and data:
            session.write(data)
        return {"ok": True}

    @_endpoint()
    def resize_terminal(self, session_id: str, cols: int = 120, rows: int = 30) -> Dict[str, Any]:
        session = self._term(session_id)
        if session is None:
            return _fail("终端会话已结束", kind="not_found")
        try:
            session.resize(int(cols), int(rows))
        except (TypeError, ValueError):
            pass
        return {"ok": True}

    @_endpoint()
    def close_terminal(self, session_id: str) -> Dict[str, Any]:
        with self._terminal_lock:
            session = self._terminals.pop(session_id, None)
        if session is not None:
            session.close()
        return {"ok": True}

    # ── Todoist ────────────────────────────────────────────

    def _todoist_token(self) -> str:
        return (self._store.get_settings().get("todoist_token") or "").strip()

    def _todoist_error(self, exc: "todoist.TodoistError") -> Dict[str, Any]:
        return _fail(str(exc), kind=f"todoist_{exc.kind}")

    @_endpoint()
    def todoist_status(self) -> Dict[str, Any]:
        """接没接 Todoist、推到哪个项目、哪些工单已经推过（纯本地，不发请求）。"""
        settings = self._store.get_settings()
        links = self._store.todoist_links()
        return {
            "has_token": bool(self._todoist_token()),
            "project": settings.get("todoist_project") or "",
            "links": links,
            "count": len(links),
            "encryption": secrets.method(),
            "encryption_error": secrets.last_error(),
        }

    @_endpoint()
    def todoist_projects(self) -> Dict[str, Any]:
        """Todoist 里能看见的项目；既用来验证 token，也给设置页的下拉框用。"""
        token = self._todoist_token()
        if not token:
            return _fail("还没填 Todoist token，先在设置里填一下", kind="todoist_token")
        try:
            return {"projects": todoist.projects(token)}
        except todoist.TodoistError as exc:
            return self._todoist_error(exc)

    @_endpoint()
    def push_to_todoist(self, project_id: str, item_id: str = "") -> Dict[str, Any]:
        """把一条工单（item_id）或整个项目推到 Todoist；推过的更新同一条任务。"""
        token = self._todoist_token()
        if not token:
            return _fail("还没填 Todoist token，先在设置里填一下", kind="todoist_token")
        project = self._store.get_project(project_id)
        if item_id:
            items = [self._store.get_work_item(item_id)]
        else:
            items = self._store.list_work_items(project_id)
            if not items:
                return _fail("这个项目还没有工单，没什么可推的", kind="validation")

        target = (self._store.get_settings().get("todoist_project") or "").strip()
        pushed: list = []
        failed: list = []
        for item in items:
            try:
                action, task_id = self._push_one(token, project, item, target)
            except todoist.TodoistError as exc:
                failed.append({"ref": item.ref, "title": item.title,
                               "error": str(exc), "kind": exc.kind})
                continue
            pushed.append({"ref": item.ref, "title": item.title,
                           "action": action, "task_id": task_id})
        links = self._store.todoist_links()
        return {
            "pushed": pushed,
            "failed": failed,
            "links": links,
            "summary": {
                "total": len(items),
                "pushed": len(pushed),
                "created": sum(1 for row in pushed if row["action"] == "created"),
                "updated": sum(1 for row in pushed if row["action"] == "updated"),
                "closed": sum(1 for row in pushed if row["action"] == "closed"),
                "failed": len(failed),
            },
        }

    def _push_one(self, token: str, project, item, target: str):
        """推一条：没有任务就新建，有就更新（完成/取消 → 关闭，重新打开 → 恢复）。

        Todoist 那边任务被删了（404）时不硬报错：丢掉旧链接，重新建一条。
        """
        payload = todoist.task_payload(project, item)
        if target:
            payload["project_id"] = target
        link = self._store.todoist_link(item.id)
        task_id = (link or {}).get("task_id", "")
        closed_keys = {
            s.key
            for s in self._store.list_project_statuses(project.id)
            if s.role in todoist.CLOSED_STATUSES
        }
        closed_now = item.status in closed_keys

        if not task_id:
            created = todoist.create_task(token, payload)
            task_id = str(created.get("id") or "")
            if not task_id:
                return "created", ""
            if closed_now:
                todoist.close_task(token, task_id)
                self._store.save_todoist_link(item.id, task_id, item.status)
                return "closed", task_id
            self._store.save_todoist_link(item.id, task_id, item.status)
            return "created", task_id

        was_closed = link.get("synced_status") in closed_keys
        try:
            if closed_now:
                if not was_closed:
                    todoist.close_task(token, task_id)
                action = "closed"
            else:
                if was_closed:
                    todoist.reopen_task(token, task_id)
                todoist.update_task(token, task_id, payload)
                action = "updated"
        except todoist.TodoistError as exc:
            if exc.status != 404:
                raise
            # 任务在 Todoist 被删了：重建一条，别让这条工单永远卡在“推过但推不动”
            self._store.drop_todoist_link(item.id)
            created = todoist.create_task(token, payload)
            task_id = str(created.get("id") or "")
            action = "created"
            if closed_now and task_id:
                todoist.close_task(token, task_id)
                action = "closed"
        self._store.save_todoist_link(item.id, task_id, item.status)
        return action, task_id

    # ── 禅道（单向：从禅道读取项目/需求/测试，创建本地工单） ──────────

    def _zentao_status_data(self) -> Dict[str, Any]:
        """禅道连接状态（纯本地，不发请求，不含明文密码）。"""
        settings = self._store.get_settings()
        local_url = (settings.get("zentao_url") or "").strip()
        account = (settings.get("zentao_account") or "").strip()
        env_url = (os.environ.get("ZENTAO_URL") or "").strip()
        if local_url:
            effective, source = local_url, "local"
        elif env_url:
            effective, source = env_url, "env"
        else:
            effective, source = "", ""
        return {
            "has_url": bool(effective),
            "url": local_url,
            "env_url": env_url,
            "effective_url": effective,
            "url_source": source,
            "account": account,
            "has_password": bool(settings.get("zentao_password")),
            "connected": settings.get("zentao_connected") == "1",
            "encryption": secrets.method(),
            "encryption_error": secrets.last_error(),
        }

    def _zentao_config(self) -> Dict[str, str]:
        """解析生效的禅道地址与凭据：本地 SQLite 优先，空则回退环境变量 ZENTAO_URL。

        地址缺失 / 非法 / 缺账号密码时抛 ``ZentaoError``。这个方法是所有发请求入口的
        唯一取址处，前端无法在任何浏览 / 创建方法里塞入自定义地址。
        """
        settings = self._store.get_settings()
        local_url = (settings.get("zentao_url") or "").strip()
        account = (settings.get("zentao_account") or "").strip()
        password = settings.get("zentao_password") or ""
        env_url = (os.environ.get("ZENTAO_URL") or "").strip()
        if local_url:
            effective, source = local_url, "local"
        elif env_url:
            effective, source = env_url, "env"
        else:
            effective, source = "", ""
        if not effective:
            raise zentao.ZentaoError(
                "尚未配置禅道服务器地址，请在设置页填写或设置环境变量 ZENTAO_URL",
                kind="config",
            )
        if not _is_http_url(effective):
            if source == "env":
                raise zentao.ZentaoError(
                    "环境变量 ZENTAO_URL 中的地址格式不正确，请检查", kind="invalid_url"
                )
            raise zentao.ZentaoError(
                "禅道服务器地址格式不正确，请填写 http/https 地址", kind="config"
            )
        if not account or not password:
            raise zentao.ZentaoError(
                "缺少禅道账号或密码，请在设置页重新填写", kind="config"
            )
        return {
            "effective": effective, "source": source,
            "account": account, "password": password, "env_url": env_url,
        }

    def _zentao_error(self, exc: "zentao.ZentaoError") -> Dict[str, Any]:
        """把 ZentaoError 转成 {ok: False, kind} 返回值；凭据失效时顺带把连接状态置为未连接。"""
        if exc.kind == "auth":
            try:
                self._store.set_setting("zentao_connected", "0")
            except Exception:  # noqa: BLE001 - 状态缓写失败不影响本次错误返回
                pass
        return _fail(str(exc), kind=f"zentao_{exc.kind}")

    @_endpoint()
    def zentao_status(self) -> Dict[str, Any]:
        """禅道配置与连接状态（纯本地，不发请求），供设置页与「从禅道同步」入口显隐。"""
        return self._zentao_status_data()

    @_endpoint(validation_field="url")
    def zentao_save_config(self, url: str = "", account: str = "", password: str = "") -> Dict[str, Any]:
        """保存并验证禅道连接配置。url 可空（依赖环境变量）；password 留空表示沿用已存密码。"""
        url = (url or "").strip()
        account = (account or "").strip()
        password = password or ""
        if url and not _is_http_url(url):
            raise ValidationError("禅道服务器地址请填写合法的 http/https 地址", field="url")
        if not account:
            raise ValidationError("禅道账号不能为空", field="account")
        settings = self._store.get_settings()
        existing_pw = settings.get("zentao_password") or ""
        effective_pw = password or existing_pw
        if not effective_pw:
            raise ValidationError("首次配置请填写禅道密码", field="password")
        # 按优先级确定生效地址：本次填的 > 本地已存 > 环境变量
        local_url = url or (settings.get("zentao_url") or "").strip()
        env_url = (os.environ.get("ZENTAO_URL") or "").strip()
        if local_url:
            effective = local_url
        elif env_url:
            effective = env_url
        else:
            return _fail(
                "尚未配置禅道服务器地址，请填写或设置环境变量 ZENTAO_URL",
                kind="zentao_config",
            )
        if not _is_http_url(effective):
            kind = "zentao_config" if local_url else "zentao_invalid_url"
            message = (
                "禅道服务器地址格式不正确，请填写 http/https 地址"
                if local_url else "环境变量 ZENTAO_URL 中的地址格式不正确，请检查"
            )
            return _fail(message, kind=kind)
        try:
            zentao.login(effective, account, effective_pw)
        except zentao.ZentaoError as exc:
            # 先验证后落库：失败不写新配置，只把连接状态置为未连接
            try:
                self._store.set_setting("zentao_connected", "0")
            except Exception:  # noqa: BLE001
                pass
            return self._zentao_error(exc)
        self._store.set_setting("zentao_url", url)
        self._store.set_setting("zentao_account", account)
        if password:
            self._store.set_setting("zentao_password", password)
        self._store.set_setting("zentao_connected", "1")
        return {"status": self._zentao_status_data()}

    @_endpoint()
    def zentao_clear_config(self) -> Dict[str, Any]:
        """清除本地保存的禅道地址 / 账号 / 密码 / 连接状态。"""
        for key in ("zentao_url", "zentao_account", "zentao_password", "zentao_connected"):
            self._store.set_setting(key, "")
        return {"status": self._zentao_status_data()}

    @_endpoint()
    def zentao_projects(self) -> Dict[str, Any]:
        """当前账号可见的禅道项目列表（同时隐式验证连通与鉴权）。"""
        try:
            cfg = self._zentao_config()
            token = zentao.login(cfg["effective"], cfg["account"], cfg["password"])
            return {"projects": zentao.projects(cfg["effective"], token)}
        except zentao.ZentaoError as exc:
            return self._zentao_error(exc)

    @_endpoint()
    def zentao_stories(self, project_id: str) -> Dict[str, Any]:
        """指定禅道项目下的「需求」列表。"""
        try:
            cfg = self._zentao_config()
            token = zentao.login(cfg["effective"], cfg["account"], cfg["password"])
            rows = zentao.stories(cfg["effective"], token, project_id)
            return {"stories": [{"id": r["id"], "title": r["title"], "ref": r["id"]} for r in rows]}
        except zentao.ZentaoError as exc:
            return self._zentao_error(exc)

    @_endpoint()
    def zentao_tests(self, project_id: str) -> Dict[str, Any]:
        """指定禅道项目下的「测试」列表（与需求分类独立）。"""
        try:
            cfg = self._zentao_config()
            token = zentao.login(cfg["effective"], cfg["account"], cfg["password"])
            rows = zentao.tests(cfg["effective"], token, project_id)
            return {"tests": [{"id": r["id"], "title": r["title"], "ref": r["id"]} for r in rows]}
        except zentao.ZentaoError as exc:
            return self._zentao_error(exc)

    @_endpoint()
    def zentao_object_detail(self, project_id: str, object_type: str, object_id: str) -> Dict[str, Any]:
        """读取单条需求 / 测试详情，用于预填表单项。"""
        if object_type not in ("story", "test"):
            return _fail("不支持的禅道对象类型", kind="validation", field="object_type")
        try:
            cfg = self._zentao_config()
            token = zentao.login(cfg["effective"], cfg["account"], cfg["password"])
            obj = zentao.object_detail(
                cfg["effective"], token, project_id, object_type, object_id
            )
            return {
                "object": {
                    "id": obj["id"], "type": object_type, "title": obj["title"],
                    "description": obj["description"], "outcome": obj["outcome"],
                }
            }
        except zentao.ZentaoError as exc:
            return self._zentao_error(exc)

    @_endpoint(validation_field="title")
    def zentao_create_item(self, project_id: str, data: dict) -> Dict[str, Any]:
        """把选定的禅道对象创建为本地工单并记录来源。project_id 是本地项目 id。"""
        if not isinstance(data, dict):
            raise ValidationError("提交的数据格式不正确")
        fields = _fields(data, WORK_ITEM_FIELDS)
        fields.pop("id", None)
        source = data.get("source")
        if source is not None and not isinstance(source, dict):
            raise ValidationError("禅道来源信息格式不正确", field="source")
        title = (fields.get("title") or "").strip()
        if not title:
            raise ValidationError("标题不能为空", field="title")
        if source:
            # 规则 A 兜底：同一禅道对象全库最多一条本地工单，手动路径与自动路径行为一致；
            # 命中回收站（软删）对象不拦截，允许重新创建
            link = self._store.find_zentao_link(
                str(source.get("zt_project_id") or ""),
                str(source.get("object_type") or ""),
                str(source.get("object_id") or ""),
            )
            if link is not None:
                return _fail(
                    f"该禅道对象已存在于项目 {link['project_name']} 的 "
                    f"{link['item_ref']}，不能重复创建",
                    kind="duplicate",
                )
        item = self._store.create_work_item(
            project_id,
            title,
            description=fields.get("description", ""),
            outcome=fields.get("outcome", ""),
            status=fields.get("status", "todo"),
            priority=fields.get("priority", "medium"),
            start_at=fields.get("start_at", ""),
            end_at=fields.get("end_at", ""),
            type=fields.get("type") or "requirement",
            iteration_id=fields.get("iteration_id", ""),
            parent_id=fields.get("parent_id", ""),
            source=source,
        )
        return {"item": _item_json(item), "source": self._store.zentao_link(item.id)}

    @_endpoint()
    def zentao_item_source(self, item_id: str) -> Dict[str, Any]:
        """某本地工单的禅道来源（纯本地）；不是同步工单返回 source: null。"""
        self._store.get_work_item(item_id)
        return {"source": self._store.zentao_link(item_id)}

    # ── 自动化任务 ───────────────────────────────────────────

    @staticmethod
    def _automation_task_json(task) -> Dict[str, Any]:
        data = asdict(task)
        data["type_label"] = task.type_label
        return data

    @staticmethod
    def _automation_run_json(run) -> Dict[str, Any]:
        data = asdict(run)
        data["status_label"] = run.status_label
        data["trigger_kind_label"] = run.trigger_kind_label
        return data

    def _automation_warning(self, zt_project: str, exclude_task_id: str,
                            exclude_project_id: str) -> Optional[Dict[str, Any]]:
        """规则 B：所配禅道项目已被另一个项目的启用中任务引用时给出确认警告（不落库）。

        命中返回 {"ok": True, "warning": {...}}，未命中返回 None。
        只比较禅道项目 id，不做筛选条件重叠判断，不强制拦截。
        """
        if not zt_project:
            return None
        references = self._store.find_enabled_tasks_by_zt_project(
            zt_project, exclude_task_id=exclude_task_id,
            exclude_project_id=exclude_project_id)
        if not references:
            return None
        names = "、".join(
            f"项目 {ref['project_name']} 的「{ref['task_name']}」" for ref in references)
        return {"ok": True, "warning": {
            "kind": "zt_project_shared",
            "references": references,
            "message": f"该禅道项目已被{names}引用，两处都会同步同一批工单，确认继续？",
        }}

    @_endpoint()
    def list_automation_tasks(self, project_id: str) -> Dict[str, Any]:
        """项目内任务列表 + 运行中进度映射（内存态）。"""
        tasks = self._store.list_automation_tasks(project_id)
        running = self._scheduler.status(project_id) if self._scheduler else {}
        return {
            "tasks": [self._automation_task_json(task) for task in tasks],
            "running": running,
        }

    @_endpoint(validation_field="name")
    def save_automation_task(self, project_id: str, data: dict) -> Dict[str, Any]:
        """创建 / 更新自动化任务（data.id 存在即更新）；成功后通知调度器重算。"""
        if not isinstance(data, dict):
            raise ValidationError("提交的数据格式不正确")
        data = dict(data)
        confirmed = bool(data.pop("confirmed", False))
        task_id = str(data.get("id") or "").strip()
        if task_id and self._scheduler and self._scheduler.is_running(task_id):
            return _fail("任务正在运行，请先停止", kind="running")
        task_type = str(data.get("type") or "zentao_sync").strip()
        if task_type == "zentao_sync" and not self._zentao_status_data()["connected"]:
            raise ValidationError("禅道连接未验证，请先在设置页完成禅道配置", field="type")
        # 规则 B：新建任务保存即启用、更新启用中任务时才需要确认；停用任务的配置修改不警告
        if not confirmed:
            warn_target = not task_id
            if task_id and not warn_target:
                try:
                    warn_target = bool(self._store.get_automation_task(task_id).enabled)
                except NotFoundError:
                    warn_target = False
            if warn_target:
                warning = self._automation_warning(
                    str(data.get("filter_zt_project") or "").strip(), task_id, project_id)
                if warning is not None:
                    return warning
        task = self._store.save_automation_task(project_id, data)
        if self._scheduler:
            self._scheduler.reload()
        return {
            "task": self._automation_task_json(task),
            "tasks": [self._automation_task_json(item)
                      for item in self._store.list_automation_tasks(project_id)],
        }

    @_endpoint()
    def delete_automation_task(self, task_id: str) -> Dict[str, Any]:
        """删除任务定义（先停执行）；执行历史与已同步工单保留。"""
        if self._scheduler:
            self._scheduler.stop_run(task_id)
        self._store.delete_automation_task(task_id)
        if self._scheduler:
            self._scheduler.reload()
        return {}

    @_endpoint()
    def set_automation_task_enabled(self, task_id: str, enabled: bool,
                                    confirmed: bool = False) -> Dict[str, Any]:
        """启用 / 停用任务；停用运行中任务等效停止。启用命中规则 B 时返回 warning 不落库。"""
        task = self._store.get_automation_task(task_id)
        if enabled:
            if not confirmed:
                warning = self._automation_warning(
                    task.filter_zt_project, task.id, task.project_id)
                if warning is not None:
                    return warning
        elif self._scheduler:
            self._scheduler.stop_run(task_id)  # 等效停止：当前条目完成后终止
        task = self._store.set_automation_task_enabled(task_id, bool(enabled))
        if self._scheduler:
            self._scheduler.reload()
        return {"task": self._automation_task_json(task)}

    @_endpoint()
    def run_automation_task(self, task_id: str) -> Dict[str, Any]:
        """手动立即运行一次（异步，不影响既定周期）；执行器忙返回 kind=busy。"""
        if self._scheduler is None:
            return _fail("调度器未启动", kind="unavailable")
        result = self._scheduler.run_now(task_id)
        if not result.get("ok"):
            return result
        return {"run": self._automation_run_json(result["run"])}

    @_endpoint()
    def stop_automation_run(self, task_id: str) -> Dict[str, Any]:
        """停止当前执行（当前条目完成后终止）；无 running 执行时幂等。"""
        if self._scheduler is not None:
            self._scheduler.stop_run(task_id)
        return {}

    @_endpoint()
    def list_automation_runs(self, task_id: str, limit: int = 50) -> Dict[str, Any]:
        """执行历史（新的在前）；任务删除后仍可查。"""
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 50
        runs = self._store.list_automation_runs(task_id, limit_value)
        return {"runs": [self._automation_run_json(run) for run in runs]}

    @_endpoint()
    def automation_status(self, project_id: str) -> Dict[str, Any]:
        """项目内各任务运行中进度（实验）：{task_id: {run_id, processed, total, started_at}}。"""
        self._store.get_project(project_id)
        running = self._scheduler.status(project_id) if self._scheduler else {}
        return {"running": running}

    # ── 桌面能力（浏览器模式下不可用） ─────────────────────────

    def pick_folder(self, initial: str = "", title: str = "") -> Dict[str, Any]:
        """弹出系统的“选择文件夹”对话框；path 为空字符串表示用户取消了。"""
        if self._dialogs is None:
            return {"ok": False, "unsupported": True}
        if title:
            try:  # 兼容只接受 initial 的对话框实现
                chosen = self._dialogs.pick_folder(initial, title=title)
            except TypeError:
                chosen = self._dialogs.pick_folder(initial)
        else:
            chosen = self._dialogs.pick_folder(initial)
        return {"ok": True, "path": chosen or ""}

    def pick_files(self, initial: str = "") -> Dict[str, Any]:
        """弹出系统的“选择文件”对话框（可多选）；paths 为空表示用户取消了。"""
        if self._dialogs is None:
            return {"ok": False, "unsupported": True}
        return {"ok": True, "paths": list(self._dialogs.pick_files(initial))}

    def pick_material_folder(self, initial: str = "") -> Dict[str, Any]:
        """弹出“选择资料文件夹”对话框，用于一次性快照录入。"""
        return self.pick_folder(initial, title="选择要添加的资料文件夹")

    def save_text(self, filename: str = "", content: str = "") -> Dict[str, Any]:
        """弹出系统的“另存为”对话框并写入文件。"""
        if self._dialogs is None:
            return {"ok": False, "unsupported": True}
        try:
            path = self._dialogs.save_text(filename, content)
        except OSError as exc:
            return _fail(f"文件没有写入成功：{exc}", kind="io")
        return {"ok": True, "saved": path is not None, "path": path or ""}

    def save_bytes(self, filename: str = "", content_base64: str = "",
                   file_type: str = "xmind") -> Dict[str, Any]:
        """弹出系统的“另存为”对话框并写入二进制（目前只有 XMind）；不套 _endpoint。"""
        if self._dialogs is None:
            return {"ok": False, "unsupported": True}
        filters = {"xmind": XMIND_FILTER}
        chosen_filter = filters.get((file_type or "").strip().lower())
        if chosen_filter is None:
            return _fail("不支持的文件类型", kind="validation", field="file_type")
        try:
            data = base64.b64decode(content_base64 or "", validate=True)
        except (binascii.Error, ValueError):
            return _fail("文件内容格式不正确", kind="validation", field="content_base64")
        if len(data) > _SAVE_BYTES_LIMIT:
            return _fail("文件太大，最多 10MB", kind="validation", field="content_base64")
        try:
            path = self._dialogs.save_bytes(filename or "画布.xmind", data, chosen_filter)
        except OSError as exc:
            return _fail(f"文件没有写入成功：{exc}", kind="io")
        return {"ok": True, "saved": path is not None, "path": path or ""}

    @_endpoint()
    def open_folder(self, project_id: str, path: str = "") -> Dict[str, Any]:
        """用系统文件管理器打开项目目录；多文件夹时 path 指定打开哪个，为空用默认。"""
        project = self._store.get_project(project_id)
        target = self._choose_path(project, path)
        if not target:
            return _fail("这个项目还没有设置项目路径，点「编辑」可以补上。", kind="info")
        if not Path(target).is_dir():
            return _fail(f"找不到目录：{target}", kind="info")
        open_directory(target)
        return {}

    # ── 画布 ────────────────────────────────────────────────

    @_endpoint()
    def list_canvases(self, project_id: str) -> Dict[str, Any]:
        """项目内的全部画布（含 missing / folder_removed 实时状态）。"""
        return {"canvases": self._store.list_canvases(project_id)}

    @_endpoint()
    def create_canvas(self, project_id: str, name: str = "", storage_path: str = "") -> Dict[str, Any]:
        row = self._store.create_canvas(project_id, name, storage_path)
        return {"canvas": row, "doc": canvas.empty_doc()}

    @_endpoint()
    def rename_canvas(self, canvas_id: str, name: str) -> Dict[str, Any]:
        return self._store.rename_canvas(canvas_id, name)

    @_endpoint()
    def relocate_canvas(self, canvas_id: str, storage_path: str = "") -> Dict[str, Any]:
        return {"canvas": self._store.relocate_canvas(canvas_id, storage_path)}

    @_endpoint()
    def delete_canvas(self, canvas_id: str) -> Dict[str, Any]:
        return self._store.delete_canvas(canvas_id)

    def _canvas_failure(self, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """读不出画布时的失败回执；读得出来返回 None。"""
        if result["status"] == "missing":
            return _fail("画布文件已缺失", kind="missing")
        if result["status"] == "corrupt":
            message = "画布文件已损坏，请检查或移除该画布"
            if result.get("reason"):
                message = f"{message}（{result['reason']}）"
            return _fail(message, kind="corrupt")
        return None

    def _canvas_nodes_meta(self, project_id: str, nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """给引用节点补 summary / broken / color；便利贴不联查。"""
        wanted = {"item": [], "case": [], "file": []}
        for node in nodes:
            kind = node.get("kind")
            if kind in wanted and node.get("ref_id"):
                wanted[kind].append(node["ref_id"])
        summaries: Dict[str, Dict[str, Dict[str, Any]]] = {"item": {}, "case": {}, "file": {}}
        if any(wanted.values()):
            summaries = self._store.canvas_ref_summaries(project_id, wanted)
        labels = {"item": "工单", "case": "用例", "file": "资料"}
        result = []
        for node in nodes:
            item = dict(node)
            kind = node.get("kind")
            if kind in labels:
                meta = summaries[kind].get(node.get("ref_id") or "")
                if meta:
                    item["summary"] = meta["summary"]
                    item["broken"] = bool(meta.get("deleted"))
                    # 工单节点跟着工单类型的配置色走：读的时候现取，不写进画布文件
                    if kind == "item":
                        item["color"] = meta.get("color") or ""
                    elif kind == "file":
                        # 图片给缩略图、音频 / 视频给播放源：都由本机服务现读，页面拿不到本机路径
                        item["file_kind"] = meta.get("kind") or "file"
                        item["thumb"] = (
                            ("/media/" + item["ref_id"]) if item["file_kind"] == "image" else ""
                        )
                        item["audio"] = (
                            ("/media/" + item["ref_id"]) if item["file_kind"] == "audio" else ""
                        )
                        item["video"] = (
                            ("/media/" + item["ref_id"]) if item["file_kind"] == "video" else ""
                        )
                else:
                    item["summary"] = f"已删除的{labels[kind]}"
                    item["broken"] = True
                    if kind == "item":
                        item["color"] = ""
                    elif kind == "file":
                        item["file_kind"] = ""
                        item["thumb"] = ""
                        item["audio"] = ""
                        item["video"] = ""
            else:
                item["summary"] = ""
                item["broken"] = False
            result.append(item)
        return result

    def _canvas_doc_with_meta(self, project_id: str, doc: Dict[str, Any]) -> Dict[str, Any]:
        result = dict(doc)
        result["nodes"] = self._canvas_nodes_meta(project_id, doc.get("nodes") or [])
        return result

    def _media_file(self, file_id: str) -> tuple:
        """画布上的预览 / 播放取文件：按资料 id 找出图片、音频或视频的本机路径与 MIME。

        只认库里登记过的资料，不接受路径——页面因此拿不到「读本机任意文件」的能力。
        这里只负责鉴权与定位，读取交给 webapp 流式 / 分段完成，免得整段视频占满内存。
        类型不符、认不出格式或文件已不在原位时抛 LookupError，由 webapp 变成 404。
        """
        try:
            file = self._store.get_project_file(file_id)
        except NotFoundError:
            raise LookupError("没有这条资料")
        if file_kind(file.path or file.vpath) not in ("image", "audio", "video"):
            raise LookupError("不是图片、音频或视频资料")
        path = Path(file.path)
        mime = MEDIA_MIME.get(path.suffix.lower())
        if mime is None:
            raise LookupError("认不出这个格式")
        if not path.is_file():
            raise LookupError("文件不在原位")
        return path, mime

    @_endpoint()
    def open_canvas(self, canvas_id: str) -> Dict[str, Any]:
        """打开画布：读文件 + 给引用节点补摘要与失效标记；不改文件。"""
        row = self._store.get_canvas(canvas_id)
        result = self._store.read_canvas_doc(canvas_id)
        failure = self._canvas_failure(result)
        if failure is not None:
            return failure
        return {"canvas": row, "doc": self._canvas_doc_with_meta(row["project_id"], result["doc"])}

    @_endpoint()
    def add_canvas_node(self, canvas_id: str, kind: str, ref_id: str = "", x: float = 0.0,
                        y: float = 0.0, text: str = "", color: str = "") -> Dict[str, Any]:
        node = self._store.add_canvas_node(
            canvas_id, kind, ref_id=ref_id, x=x, y=y, text=text, color=color)
        project_id = self._store.get_canvas(canvas_id)["project_id"]
        return {"node": self._canvas_nodes_meta(project_id, [node])[0]}

    @_endpoint()
    def update_canvas_node(self, canvas_id: str, node_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(fields, dict):
            raise ValidationError("提交的数据格式不正确", field="fields")
        payload: Dict[str, Any] = {}
        for key, value in fields.items():
            if key in ("x", "y"):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValidationError("坐标必须是数值", field=key)
            elif key in ("text", "color"):
                if not isinstance(value, str):
                    raise ValidationError("文字与颜色必须是文本", field=key)
            else:
                raise ValidationError(f"不允许修改字段：{key}", field=key)
            payload[key] = value
        node = self._store.update_canvas_node(canvas_id, node_id, payload)
        project_id = self._store.get_canvas(canvas_id)["project_id"]
        return {"node": self._canvas_nodes_meta(project_id, [node])[0]}

    @_endpoint()
    def autodraw_canvas(self, canvas_id: str) -> Dict[str, Any]:
        """自动画图：把所有工单摆上画布，并把工单关系（阻塞 / 关联 / 重复 / 父子）画成连线。"""
        result = self._store.autodraw_canvas(canvas_id)
        row = self._store.get_canvas(canvas_id)
        return {
            "canvas": row,
            "doc": self._canvas_doc_with_meta(row["project_id"], result["doc"]),
            "added_nodes": result["added_nodes"],
            "added_edges": result["added_edges"],
            "skipped_edges": result["skipped_edges"],
        }

    @_endpoint()
    def delete_canvas_node(self, canvas_id: str, node_id: str) -> Dict[str, Any]:
        return self._store.delete_canvas_node(canvas_id, node_id)

    @_endpoint()
    def add_canvas_edge(self, canvas_id: str, from_id: str, to_id: str) -> Dict[str, Any]:
        return {"edge": self._store.add_canvas_edge(canvas_id, from_id, to_id)}

    @_endpoint()
    def delete_canvas_edge(self, canvas_id: str, edge_id: str) -> Dict[str, Any]:
        return self._store.delete_canvas_edge(canvas_id, edge_id)

    @_endpoint()
    def set_canvas_edge_label(self, canvas_id: str, edge_id: str, label: str = "") -> Dict[str, Any]:
        """连线标签：空串等于清除；标签是画布私有信息，不进项目文档导出。"""
        return {"edge": self._store.set_canvas_edge_label(canvas_id, edge_id, label)}

    @_endpoint()
    def save_canvas_view(self, canvas_id: str, zoom: float, pan_x: float, pan_y: float) -> Dict[str, Any]:
        return self._store.save_canvas_view(canvas_id, zoom, pan_x, pan_y)

    @_endpoint()
    def export_canvas(self, canvas_id: str, root_id: str) -> Dict[str, Any]:
        """按指定根导出 XMind：主题文字取节点摘要，失效节点加「（已删除）」，便利贴截断。"""
        row = self._store.get_canvas(canvas_id)
        result = self._store.read_canvas_doc(canvas_id)
        failure = self._canvas_failure(result)
        if failure is not None:
            return failure
        doc = result["doc"]
        if not doc.get("nodes"):
            return _fail("画布为空，无法导出", kind="empty")
        annotated = self._canvas_doc_with_meta(row["project_id"], doc)
        tree = canvas.walk_tree(annotated, root_id)
        titles: Dict[str, str] = {}
        for node in annotated["nodes"]:
            if node["kind"] == "sticky":
                titles[node["id"]] = (node.get("text") or "")[:canvas.EXPORT_TEXT_MAX]
                continue
            text = node.get("summary") or ""
            if node.get("broken") and text and not text.startswith("已删除的"):
                text = f"{text}（已删除）"
            titles[node["id"]] = text
        payload = canvas.build_xmind(annotated, root_id, titles, row["name"])
        return {
            "filename": f"{safe_filename(row['name'])}.xmind",
            "content_base64": base64.b64encode(payload).decode("ascii"),
            "exported": len(tree["order"]),
            "skipped": tree["skipped"],
        }

    # ── 内部 ────────────────────────────────────────────────

    def _pair(self, item_id: str):
        item = self._store.get_work_item(item_id)
        return self._store.get_project(item.project_id), item
