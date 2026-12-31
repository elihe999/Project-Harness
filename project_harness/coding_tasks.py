#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动 vibe coding 的执行层：进程内的任务管理器（CodingTaskManager）。

管三件事：
- 启动：把工单交给 PTY 会话里的编码 Agent，落库后立即返回 task_id（不阻塞调用方）；
- 监督：守护线程定期 drain 会话输出、追加写日志文件、按退出码收尾、超时 / 取消强杀；
- 排队：同一工作区文件夹同时只跑一个任务；同一工单只允许一条活跃任务；
  被文件夹挡住的排进 queued，前一个结束 / 取消后按 FIFO 自动唤起下一个。

与 automation.py 一样不 import storage：Store 实例由调用方注入（鸭子类型），
避免存储层与本模块互相依赖。所有 Store 调用都是短临界区，spawn / drain 不持 Store 锁；
本模块自己的锁只保护内存里的会话表。
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import aicoder, atomcode_sessions, codex_sessions, opencode_sessions, terminal
from .models import CodingTask
from .storage import (
    ActiveCodingTaskError,
    NotFoundError,
    StoreError,
    ValidationError,
    WorkspaceBusyError,
    normalize_workspace_path,
)

# 不同工作区文件夹之间最多同时跑几个任务（全局并发上限）。
# 默认值在这里，实际值由设置项 settings.coding_max_running 决定（1–8），运行时可改。
MAX_RUNNING = 2
# 调度线程的轮询间隔（秒）
POLL_INTERVAL = 0.15
# 单个任务最长运行时间（秒）；超时强杀并记 timeout
TASK_TIMEOUT = 3600.0
# 取消时先发 Ctrl-C，等这么久还没退就强杀（秒）
CANCEL_GRACE = 3.0
# 启动后认领原生会话（AtomCode / OpenCode / Codex）的最长等待时间（秒）
AGENT_SESSION_BIND_TIMEOUT = 120.0

# 支持原生会话认领 / 进度追踪的工具 -> 纯只读会话适配模块
_AGENT_SESSION_READERS = {
    "atomcode": atomcode_sessions,
    "opencode": opencode_sessions,
    "codex": codex_sessions,
}

_INTERRUPT = "\x03"


def _fail(error: str, kind: str = "validation", **extra: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {"ok": False, "error": error, "kind": kind}
    result.update(extra)
    return result


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _ts_epoch(stamp: str) -> Optional[float]:
    """把库里的本地时间字符串（YYYY-MM-DD HH:MM:SS）换成 epoch 秒，解析不了返回 None。"""
    try:
        return datetime.strptime(str(stamp or "")[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


class CodingTaskManager:
    """任务执行管理器：内存里持有运行中的 PTY 会话，库里持有任务记录，日志写在数据库旁的文件里。"""

    def __init__(
        self,
        store,
        *,
        spawn: Optional[Callable[..., Any]] = None,
        resolve: Optional[Callable[[str, str], Dict[str, Any]]] = None,
        max_running: int = MAX_RUNNING,
        poll_interval: float = POLL_INTERVAL,
        task_timeout: float = TASK_TIMEOUT,
        cancel_grace: float = CANCEL_GRACE,
        now_fn: Optional[Callable[[], float]] = None,
        agent_sessions_dir: Optional[Path] = None,
        opencode_db_path: Optional[Path] = None,
        codex_home: Optional[Path] = None,
        autostart: bool = True,
    ) -> None:
        self._store = store
        self._spawn = spawn or terminal.spawn
        self._resolve = resolve or aicoder.resolve
        self._max_running = max(1, int(max_running))
        self._poll_interval = max(0.01, float(poll_interval))
        self._task_timeout = max(0.0, float(task_timeout))
        self._cancel_grace = max(0.0, float(cancel_grace))
        self._now = now_fn or time.time
        self._agent_sessions_dir = agent_sessions_dir
        self._opencode_db_path = Path(opencode_db_path).expanduser() if opencode_db_path else None
        self._codex_home = Path(codex_home).expanduser() if codex_home else None
        # task_id -> 原生会话认领上下文（只登记由本管理器启动且尚未绑定的受支持工具任务）
        self._unbound_agent: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._sessions: Dict[str, Any] = {}
        self._cancel_at: Dict[str, float] = {}
        self._timed_out: set = set()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # 任务成功结束后的可选钩子（由调用方注入，例如自动触发验收命令）；
        # _Manager 只负责在成功终态调用它，回调本身异常不影响状态收尾与排队唤起。
        self.on_task_succeeded: Optional[Callable[[Any], None]] = None
        if autostart:
            self.start()

    # ── 线程与生命周期 ──────────────────────────────────────

    def set_max_running(self, count: int) -> int:
        """改全局并发上限，返回生效后的值。

        调小不会打断已经在跑的任务：超出上限的排队任务等前面的结束后自然接上；
        调大后下一次启动任务或下一次调度就能多开一条。
        """
        with self._lock:
            self._max_running = max(1, int(count))
            return self._max_running

    @property
    def max_running(self) -> int:
        """当前生效的全局并发上限。"""
        with self._lock:
            return self._max_running

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="coding-task-manager", daemon=True
            )
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # 调度线程不能因为单次 tick 的异常就死掉
                pass
            self._wake.wait(self._poll_interval)
            self._wake.clear()

    def shutdown(self) -> int:
        """应用退出：停调度线程、关闭所有会话、把库里遗留的活跃任务标成 lost。"""
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        return self.reconcile()

    def reconcile(self) -> int:
        """启动恢复：关掉内存里残留的会话，库里残留的活跃任务统一标 lost。"""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._unbound_agent.clear()
            self._cancel_at.clear()
            self._timed_out.clear()
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass
        return self._store.interrupt_running_coding_tasks()

    # ── 启动 ────────────────────────────────────────────────

    def start_task(
        self,
        item_id: str,
        tool_key: str,
        prompt: str = "",
        workspace_path: str = "",
        view_mode: str = "embedded",
    ) -> Dict[str, Any]:
        """启动一条任务：同一工单有活跃任务直接拒绝；文件夹被占用则排进 queued。

        成功返回 {ok, task, queued, position?}；失败返回 {ok: False, error, kind, task_id?}。
        """
        try:
            item = self._store.get_work_item(item_id)
        except NotFoundError:
            return _fail("工单不存在或已被删除", "not_found")
        if getattr(item, "deleted_at", ""):
            return _fail("工单不存在或已被删除", "not_found")

        path_text = _clean(workspace_path)
        if not path_text:
            return _fail("项目还没有设置工作区文件夹，去项目设置里补上", "info")
        if not Path(path_text).expanduser().is_dir():
            return _fail(f"找不到项目目录：{path_text}", "info")

        resolved = self._resolve(tool_key, prompt)
        if not resolved or not resolved.get("ok"):
            return dict(resolved or _fail("无法启动 AI 开发工具"))

        with self._lock:
            running = len(self._sessions)
        desired = "running" if running < self._max_running else "queued"

        created = self._create_task(
            item, tool_key, prompt, path_text, desired, view_mode
        )
        if not created["ok"]:
            return created
        task: CodingTask = created["task"]

        if task.status == "running":
            launch = self._launch(task)
            if not launch["ok"]:
                return launch
            self._wake.set()
            return {
                "ok": True,
                "queued": False,
                "task": self._store.get_coding_task(task.id),
            }

        self._wake.set()
        queued = self._store.queued_coding_tasks()
        position = next(
            (index + 1 for index, row in enumerate(queued) if row.id == task.id), len(queued)
        )
        return {
            "ok": True,
            "queued": True,
            "position": position,
            "task": self._store.get_coding_task(task.id),
        }

    def _create_task(
        self, item, tool_key: str, prompt: str, path_text: str,
        desired: str, view_mode: str,
    ) -> Dict[str, Any]:
        """先试着按 desired 创建；文件夹被占用时回落为 queued（同工单活跃仍然拒绝）。"""
        try:
            task = self._store.create_coding_task(
                item.id, item.project_id, tool_key, prompt,
                workspace_path=path_text, status=desired, view_mode=view_mode,
            )
            return {"ok": True, "task": task}
        except ActiveCodingTaskError as exc:
            return _fail("这条工单已有执行中的任务，等它结束或先取消", "active", task_id=exc.task_id)
        except WorkspaceBusyError as exc:
            if desired != "running":
                return _fail("这个工作区文件夹已有任务在执行", "busy", task_id=exc.task_id)
            try:
                task = self._store.create_coding_task(
                    item.id, item.project_id, tool_key, prompt,
                    workspace_path=path_text, status="queued", view_mode=view_mode,
                )
                return {"ok": True, "task": task}
            except ActiveCodingTaskError as inner:
                return _fail("这条工单已有执行中的任务，等它结束或先取消", "active", task_id=inner.task_id)
        except ValidationError as exc:
            return _fail(str(exc), "validation")

    def _launch(self, task: CodingTask) -> Dict[str, Any]:
        """真正 spawn 会话；失败时把任务收尾成 failed 并返回错误。"""
        resolved = self._resolve(task.tool_key, task.prompt)
        if not resolved or not resolved.get("ok"):
            error = (resolved or {}).get("error") or "无法启动 AI 开发工具"
            self._fail_task(task.id, "failed", error)
            return _fail(error, (resolved or {}).get("kind") or "validation", task_id=task.id)
        cwd = task.norm_path or _clean(task.norm_path)
        before_agent_ids = self._snapshot_agent_sessions(task)
        try:
            session = self._spawn(list(resolved["argv"]), Path(cwd))
        except Exception as exc:
            error = f"启动失败：{exc}"
            self._fail_task(task.id, "failed", error)
            kind = "unsupported" if "终端" in str(exc) or "pywinpty" in str(exc) else "io"
            return _fail(error, kind, task_id=task.id)

        session_id = uuid.uuid4().hex
        with self._lock:
            self._sessions[task.id] = session
            if before_agent_ids is not None:
                self._unbound_agent[task.id] = {
                    "tool_key": task.tool_key,
                    "before_ids": before_agent_ids,
                    "norm_path": task.norm_path,
                    "prompt": task.prompt,
                    "since_mono": time.monotonic(),
                }
        try:
            pid = int(getattr(session, "pid", 0) or 0)
        except Exception:
            pid = 0
        try:
            self._store.update_coding_task(task.id, session_id=session_id, pid=pid)
        except StoreError:
            pass
        return {"ok": True}

    # ── 原生会话认领（AtomCode / OpenCode / Codex，仅追踪本管理器启动的任务） ──

    def _session_store_arg(self, tool_key: str):
        """各工具的只读存储位置参数（None 时由模块按环境变量/家目录解析默认位置）。"""
        if tool_key == "atomcode":
            return self._agent_sessions_dir
        if tool_key == "opencode":
            return self._opencode_db_path
        if tool_key == "codex":
            return self._codex_home
        return None

    def _snapshot_agent_sessions(self, task: CodingTask) -> Optional[set]:
        if task.tool_key not in _AGENT_SESSION_READERS or getattr(task, "agent_session_id", ""):
            return None
        reader = _AGENT_SESSION_READERS[task.tool_key]
        try:
            return reader.session_ids_for_workspace(
                task.norm_path, self._session_store_arg(task.tool_key)
            )
        except OSError:
            return set()

    def _bind_agent_sessions(self, only_task_id: Optional[str] = None) -> None:
        """按启动前快照 + 首条 prompt 匹配认领新出现的原生会话，写入 agent_session_id。"""
        with self._lock:
            pending = [
                (task_id, dict(info)) for task_id, info in self._unbound_agent.items()
                if only_task_id is None or task_id == only_task_id
            ]
        for task_id, info in pending:
            if time.monotonic() - float(info.get("since_mono") or 0) > AGENT_SESSION_BIND_TIMEOUT:
                with self._lock:
                    self._unbound_agent.pop(task_id, None)
                continue
            try:
                task = self._store.get_coding_task(task_id)
            except NotFoundError:
                with self._lock:
                    self._unbound_agent.pop(task_id, None)
                continue
            if getattr(task, "agent_session_id", ""):
                with self._lock:
                    self._unbound_agent.pop(task_id, None)
                continue
            tool_key = info.get("tool_key") or getattr(task, "tool_key", "")
            reader = _AGENT_SESSION_READERS.get(tool_key)
            if reader is None:
                with self._lock:
                    self._unbound_agent.pop(task_id, None)
                continue
            try:
                session_id = reader.find_matching_session(
                    info["before_ids"], info["norm_path"], info["prompt"],
                    self._session_store_arg(tool_key),
                )
            except OSError:
                continue
            if not session_id:
                continue
            try:
                self._store.update_coding_task(task_id, agent_session_id=session_id)
            except StoreError:
                continue  # 写库失败下一轮 tick 再试，不丢认领上下文
            with self._lock:
                self._unbound_agent.pop(task_id, None)

    def agent_progress(self, task_id: str) -> Optional[Dict[str, Any]]:
        """已绑定原生会话（AtomCode / OpenCode / Codex）的任务返回实时进度摘要；未绑定/不支持返回 None。"""
        task = self.get_task(task_id)
        session_id = getattr(task, "agent_session_id", "") if task is not None else ""
        tool_key = getattr(task, "tool_key", "") if task is not None else ""
        reader = _AGENT_SESSION_READERS.get(tool_key)
        if not session_id or reader is None:
            return None
        try:
            return reader.read_progress(session_id, self._session_store_arg(tool_key))
        except OSError:
            return None

    def _fail_task(self, task_id: str, status: str, error: str) -> None:
        try:
            self._store.finish_coding_task(task_id, status, error=error)
        except StoreError:
            pass

    # ── 调度（tick 可单独调用，便于测试） ────────────────────

    def tick(self) -> None:
        """跑一轮调度：收输出 → 收尾结束的会话 → 超时 → 取消强杀 → 唤起排队。"""
        self._bind_agent_sessions()
        self._poll_sessions()
        self._enforce_timeouts()
        self._enforce_cancel_grace()
        self._promote_queued()

    def _poll_sessions(self) -> None:
        with self._lock:
            items = list(self._sessions.items())
        for task_id, session in items:
            self._drain_and_maybe_finalize(task_id, session)

    def _drain_and_maybe_finalize(self, task_id: str, session) -> None:
        try:
            data, alive = session.drain()
        except Exception:
            data, alive = "", False
        if data:
            try:
                self._store.append_coding_task_log(task_id, data)
            except StoreError:
                pass
        if not alive:
            self._finalize(task_id, session)

    def _finalize(self, task_id: str, session) -> None:
        # 极短任务可能一个 tick 内就跑完：收尾前最后认领一次，并把认领上下文清掉
        self._bind_agent_sessions(only_task_id=task_id)
        with self._lock:
            self._sessions.pop(task_id, None)
            self._unbound_agent.pop(task_id, None)
            cancelling = self._cancel_at.pop(task_id, None) is not None
            timed_out = task_id in self._timed_out
            self._timed_out.discard(task_id)
        code = getattr(session, "exit_code", None)
        try:
            code = int(code) if code is not None else None
        except (TypeError, ValueError):
            code = None
        if timed_out:
            status, error = "timeout", "执行超时，已终止"
        elif cancelling:
            status, error = "cancelled", "已取消"
        elif code == 0:
            status, error = "succeeded", ""
        else:
            status = "failed"
            error = f"进程退出码 {code}" if code is not None else "进程异常结束"
        try:
            finished = self._store.finish_coding_task(task_id, status, exit_code=code, error=error)
        except StoreError:
            finished = None
        if status == "succeeded" and finished is not None and self.on_task_succeeded is not None:
            try:
                self.on_task_succeeded(finished)
            except Exception:
                pass  # 可选钩子出错不影响任务收尾
        self._wake.set()

    def _enforce_timeouts(self) -> None:
        if self._task_timeout <= 0:
            return
        now = self._now()
        with self._lock:
            task_ids = list(self._sessions.keys())
        for task_id in task_ids:
            try:
                task = self._store.get_coding_task(task_id)
            except NotFoundError:
                continue
            started = _ts_epoch(task.started_at)
            if started is None or now - started < self._task_timeout:
                continue
            with self._lock:
                self._timed_out.add(task_id)
                session = self._sessions.get(task_id)
            if session is None:
                continue
            try:
                session.close()
            except Exception:
                pass
            self._drain_and_maybe_finalize(task_id, session)

    def _enforce_cancel_grace(self) -> None:
        now = self._now()
        with self._lock:
            expired = [
                task_id for task_id, at in self._cancel_at.items()
                if now - at >= self._cancel_grace and task_id in self._sessions
            ]
        for task_id in expired:
            session = self._sessions.get(task_id)
            if session is None:
                continue
            try:
                session.close()
            except Exception:
                pass
            self._drain_and_maybe_finalize(task_id, session)

    def _promote_queued(self) -> None:
        with self._lock:
            running = len(self._sessions)
        if running >= self._max_running:
            return
        for task in self._store.queued_coding_tasks():
            if running >= self._max_running:
                break
            if self._store.running_task_in_workspace(task.norm_path) is not None:
                continue
            try:
                moved = self._store.update_coding_task(task.id, status="running")
            except (ActiveCodingTaskError, WorkspaceBusyError, ValidationError):
                continue
            if self._launch(moved)["ok"]:
                running += 1

    # ── 查询 / 交互 ─────────────────────────────────────────

    def list_tasks(
        self,
        item_id: Optional[str] = None,
        project_id: Optional[str] = None,
        active_only: bool = False,
        limit: int = 50,
    ) -> List[CodingTask]:
        return self._store.list_coding_tasks(
            item_id=item_id, project_id=project_id, active_only=active_only, limit=limit
        )

    def get_task(self, task_id: str) -> Optional[CodingTask]:
        try:
            return self._store.get_coding_task(task_id)
        except NotFoundError:
            return None

    def alive(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._sessions

    def read_log(self, task_id: str, cursor: int = 0) -> Dict[str, Any]:
        """按字节游标读任务输出；cursor 是上次返回的 cursor（绝对字节偏移），0 表示从头回放。"""
        task = self.get_task(task_id)
        if task is None:
            return _fail("执行任务不存在或已被删除", "not_found")
        try:
            log = self._store.read_coding_task_log(task_id, cursor)
        except NotFoundError:
            return _fail("执行任务不存在或已被删除", "not_found")
        return {
            "ok": True,
            "task": task,
            "data": log["data"],
            "cursor": log["cursor"],
            "truncated": log["truncated"],
            "log_size": log["log_size"],
            "alive": self.alive(task_id),
            "agent_progress": self.agent_progress(task_id),
        }

    def set_view_mode(self, task_id: str, view_mode: str) -> Dict[str, Any]:
        """切换展示态（embedded / window / minimized）；只改展示，不动执行态。"""
        try:
            task = self._store.update_coding_task(task_id, view_mode=view_mode)
        except NotFoundError:
            return _fail("执行任务不存在或已被删除", "not_found")
        except ValidationError as exc:
            return _fail(str(exc), "validation")
        return {"ok": True, "task": task}

    def minimize_task(self, task_id: str) -> Dict[str, Any]:
        return self.set_view_mode(task_id, "minimized")

    def attach_task(self, task_id: str, view_mode: str = "window") -> Dict[str, Any]:
        return self.set_view_mode(task_id, view_mode)

    def write_input(self, task_id: str, data: str) -> Dict[str, Any]:
        """把输入（含确认 / 追问）写进任务的 PTY 会话。"""
        session = self._session(task_id)
        if session is None:
            if self.get_task(task_id) is None:
                return _fail("执行任务不存在或已被删除", "not_found")
            return _fail("终端会话已结束", "not_found")
        if isinstance(data, str) and data:
            try:
                session.write(data)
            except Exception as exc:
                return _fail(f"写入失败：{exc}", "io")
        return {"ok": True}

    def resize_task(self, task_id: str, cols: int = 120, rows: int = 30) -> Dict[str, Any]:
        session = self._session(task_id)
        if session is None:
            if self.get_task(task_id) is None:
                return _fail("执行任务不存在或已被删除", "not_found")
            return _fail("终端会话已结束", "not_found")
        try:
            session.resize(int(cols) or 120, int(rows) or 30)
        except Exception:
            pass
        return {"ok": True}

    def cancel_task(self, task_id: str) -> Dict[str, Any]:
        """取消任务：queued 直接取消；running 先发 Ctrl-C，超过 grace 再强杀。"""
        task = self.get_task(task_id)
        if task is None:
            return _fail("执行任务不存在或已被删除", "not_found")
        if not task.active:
            return {"ok": True, "task": task, "already": True}
        if task.status == "queued":
            try:
                done = self._store.finish_coding_task(task_id, "cancelled", error="已取消")
            except StoreError as exc:
                return _fail(str(exc), "validation")
            self._wake.set()
            return {"ok": True, "task": done}

        with self._lock:
            session = self._sessions.get(task_id)
            if session is not None:
                self._cancel_at[task_id] = self._now()
        if session is None:
            # 会话已经不在内存里（崩溃 / 重启残留）：直接收尾
            try:
                done = self._store.finish_coding_task(task_id, "cancelled", error="已取消")
            except StoreError:
                done = task
            self._wake.set()
            return {"ok": True, "task": done}
        try:
            interrupt = getattr(session, "interrupt", None)
            if callable(interrupt):
                interrupt()
            else:
                session.write(_INTERRUPT)
        except Exception:
            pass
        self._wake.set()
        return {"ok": True, "task": task, "cancelling": True}

    def delete_task(self, task_id: str) -> Dict[str, Any]:
        try:
            self._store.delete_coding_task(task_id)
        except NotFoundError:
            return _fail("执行任务不存在或已被删除", "not_found")
        except ValidationError as exc:
            return _fail(str(exc), "validation")
        return {"ok": True}

    def _session(self, task_id: str):
        with self._lock:
            return self._sessions.get(task_id)
