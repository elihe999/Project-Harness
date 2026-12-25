# -*- coding: utf-8 -*-
"""自动化：进程内的任务调度与执行引擎。

分两层：**调度器（Scheduler）** 管时间（单守护线程，Condition 等待最近到点任务），
**执行器（Runner）** 管一次同步的全过程（全局同一时间最多一个执行，daemon 线程，
停止用 threading.Event 协作——当前条目处理完后终止）。

与 Store 锁的关系：HTTP 请求全部发生在 Store 锁外，Store 调用都是短临界区，
UI / 调度 / 执行三个线程共享一个 Store 不会互相饿死。本模块不 import storage，
Store 实例由调用方注入（鸭子类型），避免存储层与本模块互相依赖。
"""

from __future__ import annotations

import copy
import json
import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import zentao
from .models import DEFAULT_TYPE_KEY, AutomationRun, AutomationTask
from .zentao import ZentaoError

# 一次执行的总耗时上限（秒）：超时提前终止，终态记 failed
EXECUTION_TIMEOUT = 600
# 连续失败达到该条数即熔断（终态 failed），避免对失效配置空转
MAX_CONSECUTIVE_FAILURES = 5
# 执行明细（detail）的条数上限，超出截断
DETAIL_MAX_ENTRIES = 200

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_DATE_FORMAT = "%Y-%m-%d"


def _parse_datetime(value: str) -> Optional[datetime]:
    """解析本地时间字符串；非法或为空返回 None。"""
    try:
        return datetime.strptime(value, _DATETIME_FORMAT)
    except (ValueError, TypeError):
        return None


def _parse_date(value: str) -> Optional[date]:
    """解析 YYYY-MM-DD；非法或为空返回 None。"""
    try:
        return datetime.strptime((value or "")[:10], _DATE_FORMAT).date()
    except (ValueError, TypeError):
        return None


# ── 纯函数组 ────────────────────────────────────────────────


def next_fire(task: AutomationTask, now: datetime) -> datetime:
    """下一次触发时刻，永远返回 > now 的时刻（错过不补跑，直接取下一个周期）。

    daily：今天 schedule_time 已过则取明天；interval：从 last_run_at（无则 created_at）
    按 N 小时步进到第一个 > now 的时刻；都取不到基准时以 now 为基准。
    """
    if task.schedule_kind == "interval":
        hours = task.interval_hours if task.interval_hours > 0 else 1
        step = timedelta(hours=hours)
        base = _parse_datetime(task.last_run_at) or _parse_datetime(task.created_at) or now
        candidate = base + step
        while candidate <= now:
            candidate += step
        return candidate
    # daily：schedule_time 形如 "09:30"
    try:
        hour, minute = (int(part) for part in task.schedule_time.split(":"))
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except (ValueError, AttributeError):
        candidate = now
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def window_range(date_field: str, days: int, today: date) -> Optional[Tuple[date, date]]:
    """动态日程窗口：(起, 止) 含当天的未来 N 天区间；配置不完整时返回 None。"""
    if date_field not in ("est_started", "deadline") or days <= 0:
        return None
    return (today, today + timedelta(days=days - 1))


def match_filters(obj: Dict[str, str], task: AutomationTask, window: Optional[Tuple[date, date]]) -> bool:
    """对象是否命中任务的全部筛选条件；空条件不限制，全部条件按 AND 组合。

    obj 是规范化后的禅道对象（需带 object_type / priority / assigned_to / status /
    module / est_started / deadline 字段，由调用方按来源补上 object_type）。
    配置了日程窗口时，对象对应日期字段必须落在窗口内；日期缺失或非法视为不命中。
    """
    if task.filter_kind and obj.get("object_type", "") != task.filter_kind:
        return False
    if task.filter_priority and obj.get("priority", "") != task.filter_priority:
        return False
    if task.filter_assignee and obj.get("assigned_to", "") != task.filter_assignee:
        return False
    if task.filter_status and obj.get("status", "") != task.filter_status:
        return False
    if task.filter_module and obj.get("module", "") != task.filter_module:
        return False
    if window is not None:
        value = _parse_date(obj.get(task.window_date_field, ""))
        if value is None or not (window[0] <= value <= window[1]):
            return False
    return True


def map_priority(zt_priority: str) -> str:
    """禅道优先级（1/2/3/4）→ 本地优先级；未知值一律按 medium。"""
    return {"1": "high", "2": "medium", "3": "low"}.get(str(zt_priority or "").strip(), "medium")

def _fmt(moment: datetime) -> str:
    return moment.strftime(_DATETIME_FORMAT)


# ── 禅道客户端封装 ────────────────────────────────────────────


class ZentaoClient:
    """一次执行所用的禅道客户端：先 login 换 token，之后各请求复用。

    包装 zentao 模块的纯函数，给 Runner 一个可替换的对象接口（测试注入假客户端）。
    """

    def __init__(self, base: str, account: str, password: str) -> None:
        self._base = base
        self._account = account
        self._password = password
        self._token = ""

    def login(self) -> None:
        self._token = zentao.login(self._base, self._account, self._password)

    def stories(self, project_id: str) -> List[Dict[str, str]]:
        return zentao.stories(self._base, self._token, project_id)

    def tests(self, project_id: str) -> List[Dict[str, str]]:
        return zentao.tests(self._base, self._token, project_id)

    def object_detail(self, object_type: str, object_id: str) -> Dict[str, str]:
        return zentao.object_detail(self._base, self._token, "", object_type, object_id)


# ── 执行器 ──────────────────────────────────────────────────


class Runner:
    """单次同步执行的全流程。同一时间全局最多一个执行（由 Scheduler 保证互斥）。

    循环体顺序：拉详情（HTTP，Store 锁外）→ 全库反查来源（Store）→
    创建 / 更新 / 跳过（Store）→ 更新内存进度。每条之间检查停止标记与总超时。
    """

    def __init__(self, store, now_fn: Callable[[], datetime] = datetime.now) -> None:
        self._store = store
        self._now_fn = now_fn

    def execute(
        self,
        task: AutomationTask,
        run: AutomationRun,
        stop_event: threading.Event,
        client,
        progress: Optional[Callable[[str, str, int, int, str], None]] = None,
    ) -> AutomationRun:
        """执行一次同步并回写终态；task 在开跑时深拷贝（编辑不影响本次执行）。"""
        task = copy.deepcopy(task)
        counts = {"created": 0, "updated": 0, "failed": 0, "skipped": 0, "duplicate": 0}
        details: List[Dict[str, str]] = []
        notes: List[str] = []
        started = self._now_fn()
        deadline = started + timedelta(seconds=EXECUTION_TIMEOUT)
        status = "success"
        try:
            client.login()
            candidates = self._fetch_candidates(task, client)
        except ZentaoError as exc:
            if exc.kind == "auth":
                self._store.set_setting("zentao_connected", "0")
            return self._finish(run, task, "failed", counts,
                                f"禅道访问失败：{exc}", details, started)
        window = window_range(task.window_date_field, task.window_days, started.date())
        matched = []
        for obj in candidates:
            if match_filters(obj, task, window):
                matched.append(obj)
            else:
                counts["skipped"] += 1
        target_type = task.target_type
        if target_type:
            known = {item_type.key for item_type in self._store.list_item_types()}
            if target_type not in known:
                notes.append(f"目标类型 {target_type} 已不存在，回退默认类型")
                target_type = ""
        total = len(matched)
        consecutive_failures = 0
        for index, obj in enumerate(matched, 1):
            if stop_event.is_set():
                status = "stopped"
                break
            if self._now_fn() > deadline:
                status = "failed"
                notes.append("执行超时（超过 10 分钟）")
                break
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                status = "failed"
                notes.append(f"连续失败达 {MAX_CONSECUTIVE_FAILURES} 条，已熔断")
                break
            label = f"{obj.get('object_type', '')}#{obj.get('id', '')}"
            try:
                detail = client.object_detail(obj["object_type"], obj["id"])
                for key in ("priority", "assigned_to", "status", "module",
                            "est_started", "deadline"):
                    if not detail.get(key):
                        detail[key] = obj.get(key, "")
                link = self._store.find_zentao_link(
                    task.filter_zt_project, obj["object_type"], obj["id"])
                if link is not None and link["project_id"] == task.project_id:
                    self._store.update_work_item(
                        link["item_id"], title=detail["title"],
                        description=detail["description"], outcome=detail["outcome"])
                    counts["updated"] += 1
                elif link is not None:
                    counts["duplicate"] += 1
                    details.append({
                        "kind": "duplicate", "object": label,
                        "title": detail["title"] or obj.get("title", ""),
                        "reason": f"已存在于项目 {link['project_name']} 的 {link['item_ref']}",
                    })
                else:
                    self._store.create_work_item(
                        task.project_id,
                        detail["title"] or obj.get("title", "") or label,
                        description=detail["description"], outcome=detail["outcome"],
                        status="",
                        priority=map_priority(detail.get("priority", "")),
                        type=target_type or DEFAULT_TYPE_KEY,
                        source={
                            "zt_project_id": task.filter_zt_project,
                            "zt_project_name": task.filter_zt_project_name,
                            "object_type": obj["object_type"],
                            "object_id": obj["id"],
                            "object_title": detail["title"] or obj.get("title", ""),
                        },
                    )
                    counts["created"] += 1
                consecutive_failures = 0
            except ZentaoError as exc:
                if exc.kind == "auth":
                    self._store.set_setting("zentao_connected", "0")
                    status = "failed"
                    notes.append(f"禅道认证失败：{exc}")
                    break
                counts["failed"] += 1
                consecutive_failures += 1
                details.append({"kind": "failed", "object": label,
                                "title": obj.get("title", ""), "reason": str(exc)})
            except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批
                counts["failed"] += 1
                consecutive_failures += 1
                details.append({"kind": "failed", "object": label,
                                "title": obj.get("title", ""), "reason": str(exc)})
            if progress is not None:
                progress(task.id, run.id, index, total, _fmt(started))
        if status not in ("stopped", "failed"):
            status = "partial" if counts["failed"] > 0 else "success"
        return self._finish(run, task, status, counts, "；".join(notes), details, started)

    def _fetch_candidates(self, task: AutomationTask, client) -> List[Dict[str, str]]:
        """按 filter_kind 拉需求 / 测试列表，并补上 object_type 供筛选与来源记录。"""
        candidates: List[Dict[str, str]] = []
        if task.filter_kind in ("", "story"):
            for row in client.stories(task.filter_zt_project):
                row["object_type"] = "story"
                candidates.append(row)
        if task.filter_kind in ("", "test"):
            for row in client.tests(task.filter_zt_project):
                row["object_type"] = "test"
                candidates.append(row)
        return candidates

    def _finish(
        self,
        run: AutomationRun,
        task: AutomationTask,
        status: str,
        counts: Dict[str, int],
        message: str,
        details: List[Dict[str, str]],
        started: datetime,
    ) -> AutomationRun:
        """回写终态与统计（明细截断 200 条），并回填任务的 last_run_at。"""
        detail_json = ""
        if details:
            detail_json = json.dumps(details[:DETAIL_MAX_ENTRIES], ensure_ascii=False)
        finished = self._store.finish_automation_run(
            run.id, status, counts, message, detail_json, _fmt(self._now_fn()))
        self._store.touch_automation_task_run(task.id, _fmt(started))
        return finished


# ── 调度器 ──────────────────────────────────────────────────


class Scheduler:
    """单守护线程调度：管理全部启用任务的下次触发时刻，到点分发执行。

    - 同一时间全局最多 1 个执行；撞车（同任务在跑 / 执行器忙）记 skipped 记录
    - 错过不补跑：next_fire 永远返回未来时刻
    - 停止语义：stop() 只停止分发，进行中的执行由 stop_run 的 Event 协作终止
    - synchronous=True 时不另起执行线程（测试用，_tick 同步跑完整次执行）
    """

    def __init__(
        self,
        store,
        client_factory: Callable[[], Any],
        now_fn: Callable[[], datetime] = datetime.now,
        synchronous: bool = False,
    ) -> None:
        self._store = store
        self._client_factory = client_factory
        self._now_fn = now_fn
        self._synchronous = synchronous
        self._cond = threading.Condition()
        self._thread: Optional[threading.Thread] = None
        self._stopping = False
        self._current: Optional[Dict[str, Any]] = None
        self._progress: Dict[str, Dict[str, Any]] = {}

    def start(self) -> None:
        """启动恢复：修复遗留 running 记录，重算全部启用任务的 next_run_at。"""
        self._store.interrupt_running_automation_runs()
        now = self._now_fn()
        for task in self._store.list_enabled_automation_tasks():
            self._store.set_automation_task_next_run(task.id, _fmt(next_fire(task, now)))
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="automation-scheduler")
        self._thread.start()

    def stop(self) -> None:
        """停止分发；不强制中断进行中的执行（由应用退出兜底，启动恢复时修复）。"""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def reload(self) -> None:
        """任务增删改 / 启停后唤醒重算调度。"""
        with self._cond:
            self._cond.notify_all()

    def run_now(self, task_id: str) -> Dict[str, Any]:
        """手动立即运行一次（异步）；不影响既定的 next_run_at。"""
        task = self._store.get_automation_task(task_id)
        if not task.enabled:
            return {"ok": False, "kind": "validation", "error": "任务已停用，无法运行"}
        with self._cond:
            if self._current is not None:
                return {"ok": False, "kind": "busy", "error": "有任务正在执行，请稍后"}
            run = self._start_run(task, "manual")
        return {"ok": True, "run": run}

    def stop_run(self, task_id: str) -> Dict[str, Any]:
        """置该任务当前执行的停止标记；无 running 执行时幂等。"""
        with self._cond:
            if self._current is not None and self._current["task_id"] == task_id:
                self._current["stop_event"].set()
        return {"ok": True}

    def is_running(self, task_id: str) -> bool:
        """该任务当前是否有进行中的执行。"""
        with self._cond:
            return self._current is not None and self._current["task_id"] == task_id

    def status(self, project_id: str) -> Dict[str, Dict[str, Any]]:
        """项目内各任务运行中进度（内存态，不落库）：{task_id: {run_id, processed, total, started_at}}。

        执行刚启动、首条还没处理完时 progress 回调还没填充，此时补一条 0/0 的初始进度——
        否则极短的执行会完全观察不到「运行中」。
        """
        with self._cond:
            result = {
                task_id: dict(progress)
                for task_id, progress in self._progress.items()
                if progress.get("project_id") == project_id
            }
            current = self._current
            if (
                current is not None
                and current.get("project_id") == project_id
                and current["task_id"] not in result
            ):
                result[current["task_id"]] = {
                    "run_id": current["run_id"],
                    "project_id": project_id,
                    "processed": 0,
                    "total": 0,
                    "started_at": "",
                }
            return result

    # ── 内部 ────────────────────────────────────────────────

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                next_at = self._nearest_due()
            except Exception:  # noqa: BLE001 - 存储不可用（应用退出中）：长睡等 stop
                next_at = None
            with self._cond:
                if self._stopping:
                    return
                if next_at is None:
                    wait = 3600.0  # 无启用任务时长睡，reload() 唤醒
                else:
                    wait = max(0.5, (next_at - self._now_fn()).total_seconds())
                self._cond.wait(wait)
                if self._stopping:
                    return
            try:
                self._tick(self._now_fn())
            except Exception:  # noqa: BLE001 - 单次分发失败不能让调度线程死掉
                continue

    def _nearest_due(self) -> Optional[datetime]:
        """全部启用任务中最近的触发时刻；没有启用任务时返回 None。"""
        moments = []
        for task in self._store.list_enabled_automation_tasks():
            due = _parse_datetime(task.next_run_at)
            if due is not None:
                moments.append(due)
        return min(moments) if moments else None

    def _tick(self, now: datetime) -> None:
        """检查到点任务并分发；撞车记 skipped 并推进 next_run_at。"""
        for task in self._store.list_enabled_automation_tasks():
            due = _parse_datetime(task.next_run_at)
            if due is None or due > now:
                continue
            with self._cond:
                busy = self._current is not None
            if busy:
                self._store.record_automation_skip(task, _fmt(now), "上次执行未结束或执行器忙")
            else:
                self._start_run(task, "schedule", now)
            fresh = self._store.get_automation_task(task.id)
            self._store.set_automation_task_next_run(task.id, _fmt(next_fire(fresh, now)))

    def _start_run(
        self, task: AutomationTask, trigger: str, now: Optional[datetime] = None
    ) -> AutomationRun:
        """创建 running 记录并启动执行（调用方须已确认执行器空闲）。"""
        moment = now or self._now_fn()
        run = self._store.create_automation_run(
            task.id, task.project_id, task.name, trigger, started_at=_fmt(moment))
        stop_event = threading.Event()

        def work() -> None:
            try:
                try:
                    client = self._client_factory()
                except ZentaoError as exc:
                    self._store.finish_automation_run(
                        run.id, "failed", message=f"禅道配置不可用：{exc}",
                        finished_at=_fmt(self._now_fn()))
                    return
                Runner(self._store, now_fn=self._now_fn).execute(
                    task, run, stop_event, client, progress=self._on_progress)
            except Exception:  # noqa: BLE001 - 执行线程的意外不能让调度线程死掉
                try:
                    self._store.finish_automation_run(
                        run.id, "failed", message="执行出现未预期错误",
                        finished_at=_fmt(self._now_fn()))
                except Exception:  # noqa: BLE001
                    pass
            finally:
                with self._cond:
                    self._current = None
                    self._progress.pop(task.id, None)
                    self._cond.notify_all()

        with self._cond:
            self._current = {"task_id": task.id, "run_id": run.id,
                             "project_id": task.project_id, "stop_event": stop_event}
        if self._synchronous:
            work()
        else:
            threading.Thread(
                target=work, daemon=True, name=f"automation-run-{run.id[:8]}").start()
        return run

    def _on_progress(
        self, task_id: str, run_id: str, processed: int, total: int, started_at: str
    ) -> None:
        current = self._current
        project_id = current.get("project_id", "") if current else ""
        with self._cond:
            self._progress[task_id] = {
                "run_id": run_id, "project_id": project_id,
                "processed": processed, "total": total, "started_at": started_at,
            }