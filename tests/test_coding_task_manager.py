#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M2 执行层：CodingTaskManager 的启动、排队、日志、收尾、取消、超时与恢复。

用假会话（FakeSession）注入，不依赖真实 PTY；真实 ConPTY 只在 test_coding_tasks
的存储层测不到，这里用 spawn 工厂脚本化输出与退出码，tick() 手动推进保证确定性。
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from project_harness import terminal
from project_harness.coding_tasks import CodingTaskManager
from project_harness.storage import Store, normalize_workspace_path


class FakeSession:
    """脚本化的终端会话：drain 取走待读输出并告知存活，退出码在结束后可读。"""

    def __init__(self, pid=4242):
        self.pid = pid
        self.exit_code = None
        self.writes = []
        self.resized = []
        self.closed = False
        self.interrupts = 0
        self._alive = True
        self._pending = []
        self._final_code = 0

    def feed(self, text):
        self._pending.append(text)

    def finish(self, code=0):
        self._final_code = code
        self._alive = False

    def drain(self):
        data = "".join(self._pending)
        self._pending.clear()
        if not self._alive:
            self.exit_code = self._final_code
        return data, self._alive

    def write(self, data):
        self.writes.append(data)

    def interrupt(self):
        self.interrupts += 1
        self.writes.append("\x03")

    def resize(self, cols, rows):
        self.resized.append((cols, rows))

    def close(self):
        self.closed = True
        self._alive = False


class ManagerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "test.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("演示项目")
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.item = self.store.create_work_item(self.project.id, "用户登录")
        self.clock = {"now": 1_000_000.0}
        self.sessions = []
        self.spawned = []
        self.spawn_error = None
        self.manager = None

    def make_manager(self, **kwargs):
        def spawn(argv, cwd):
            if self.spawn_error is not None:
                raise self.spawn_error
            session = FakeSession(pid=4000 + len(self.sessions))
            self.sessions.append(session)
            self.spawned.append((list(argv), Path(cwd)))
            return session

        def resolve(tool_key, prompt):
            if tool_key != "opencode":
                return {"ok": False, "error": "未知的 AI 开发工具", "kind": "validation"}
            if not str(prompt or "").strip():
                return {"ok": False, "error": "提示词是空的，没法启动", "kind": "validation"}
            return {"ok": True, "exe": "opencode", "argv": ["opencode", "--prompt", prompt]}

        self.manager = CodingTaskManager(
            self.store, spawn=spawn, resolve=resolve, autostart=False,
            now_fn=lambda: self.clock["now"], **kwargs,
        )
        self.addCleanup(self.manager.shutdown)
        return self.manager

    def new_item(self, title="另一条工单"):
        return self.store.create_work_item(self.project.id, title)

    def start(self, item=None, ws=None, **kwargs):
        return self.manager.start_task(
            (item or self.item).id,
            kwargs.pop("tool_key", "opencode"),
            kwargs.pop("prompt", "实现登录功能"),
            workspace_path=str(ws if ws is not None else self.ws),
            **kwargs,
        )


class StartTestCase(ManagerTestCase):
    def test_start_runs_task_and_records_session(self):
        manager = self.make_manager()
        result = self.start()
        self.assertTrue(result["ok"])
        self.assertFalse(result["queued"])
        task = result["task"]
        self.assertEqual(task.status, "running")
        self.assertTrue(task.session_id)
        self.assertEqual(task.pid, 4000)
        self.assertEqual(len(self.sessions), 1)
        argv, cwd = self.spawned[0]
        self.assertEqual(argv[:2], ["opencode", "--prompt"])
        self.assertEqual(str(cwd), normalize_workspace_path(self.ws))
        self.assertEqual(manager.get_task(task.id).session_id, task.session_id)

    def test_second_click_is_rejected_with_existing_task(self):
        self.make_manager()
        first = self.start()
        second = self.start()
        self.assertFalse(second["ok"])
        self.assertEqual(second["kind"], "active")
        self.assertEqual(second["task_id"], first["task"].id)
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(len(self.store.list_coding_tasks(item_id=self.item.id)), 1)

    def test_workspace_missing_and_empty(self):
        self.make_manager()
        self.assertFalse(self.start(ws="")["ok"])
        self.assertEqual(self.start(ws="")["kind"], "info")
        missing = self.start(ws=self.tmp / "nope")
        self.assertEqual(missing["kind"], "info")
        self.assertIn("找不到项目目录", missing["error"])

    def test_unknown_tool_and_empty_prompt_do_not_create_task(self):
        self.make_manager()
        bad_tool = self.start(tool_key="nope")
        self.assertFalse(bad_tool["ok"])
        bad_prompt = self.start(prompt="   ")
        self.assertFalse(bad_prompt["ok"])
        self.assertEqual(self.store.list_coding_tasks(), [])

    def test_spawn_failure_marks_failed_and_allows_retry(self):
        self.make_manager()
        self.spawn_error = RuntimeError("当前环境不支持内嵌终端")
        failed = self.start()
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["kind"], "unsupported")
        task = self.store.get_coding_task(failed["task_id"])
        self.assertEqual(task.status, "failed")
        self.assertIn("启动失败", task.error)
        self.assertIsNone(self.store.active_coding_task(self.item.id))
        self.spawn_error = None
        retry = self.start()
        self.assertTrue(retry["ok"])
        self.assertEqual(retry["task"].attempt, 2)


class QueueTestCase(ManagerTestCase):
    def test_same_folder_queues_then_promotes_fifo(self):
        self.make_manager()
        first = self.start()
        other = self.new_item("第二个任务")
        queued = self.start(item=other)
        self.assertTrue(queued["ok"])
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["position"], 1)
        self.assertEqual(queued["task"].status, "queued")
        self.assertEqual(len(self.sessions), 1)

        self.manager.tick()  # 文件夹仍被占用，不唤起
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "queued")

        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(first["task"].id).status, "succeeded")
        promoted = self.store.get_coding_task(queued["task"].id)
        self.assertEqual(promoted.status, "running")
        self.assertEqual(len(self.sessions), 2)
        self.assertEqual(promoted.attempt, 1)

    def test_global_parallel_limit(self):
        self.make_manager(max_running=2)
        items = [self.new_item(f"工单{i}") for i in range(3)]
        spaces = []
        for index in range(3):
            folder = self.tmp / f"space{index}"
            folder.mkdir()
            spaces.append(folder)
        results = [self.start(item=item, ws=folder) for item, folder in zip(items, spaces)]
        self.assertEqual([r["queued"] for r in results], [False, False, True])
        self.assertEqual(len(self.sessions), 2)

        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(results[2]["task"].id).status, "running")
        self.assertEqual(len(self.sessions), 3)

    def test_folder_busy_queues_even_when_slot_free(self):
        self.make_manager(max_running=2)
        first = self.start()
        queued = self.start(item=self.new_item("同文件夹"))
        self.assertTrue(queued["queued"])
        self.manager.tick()
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "queued")
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "running")

    def test_cancel_queued_is_immediate_and_never_promoted(self):
        self.make_manager()
        first = self.start()
        queued = self.start(item=self.new_item("排队者"))
        cancelled = self.manager.cancel_task(queued["task"].id)
        self.assertTrue(cancelled["ok"])
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "cancelled")
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(len(self.sessions), 1)  # 已取消的不会在释放后被唤起
        self.assertEqual(self.store.get_coding_task(first["task"].id).status, "succeeded")


class MaxRunningTestCase(ManagerTestCase):
    """全局并发上限可配置：设置改了立刻生效，调小不打断在跑的任务。"""

    def test_set_max_running_changes_the_cap(self):
        manager = self.make_manager(max_running=2)
        self.assertEqual(manager.max_running, 2)
        self.assertEqual(manager.set_max_running(4), 4)
        self.assertEqual(manager.max_running, 4)
        self.assertEqual(manager.set_max_running(0), 1)  # 至少留一个位置

    def test_lower_cap_queues_new_tasks_but_keeps_running_ones(self):
        manager = self.make_manager(max_running=3)
        spaces = []
        for index in range(3):
            folder = self.tmp / f"space{index}"
            folder.mkdir()
            spaces.append(folder)
        items = [self.new_item(f"工单{i}") for i in range(3)]
        running = [
            self.start(item=item, ws=folder)
            for item, folder in zip(items, spaces)
        ]
        self.assertEqual([r["queued"] for r in running], [False, False, False])
        self.assertEqual(len(self.sessions), 3)

        # 调到 1：已经在跑的三条照旧跑完，新来的只能排队
        manager.set_max_running(1)
        fourth = self.tmp / "space3"
        fourth.mkdir()
        queued = self.start(item=self.new_item("后来的"), ws=fourth)
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["task"].status, "queued")
        self.assertEqual(len(self.sessions), 3)

        # 调回 2：还有两条在跑，仍然占满位置，排队的那条继续等
        manager.set_max_running(2)
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "queued")

        # 再空出一个位置，排队的那条接上
        self.sessions[1].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(queued["task"].id).status, "running")
        self.assertEqual(len(self.sessions), 4)


class LogTestCase(ManagerTestCase):
    def test_log_appends_and_cursor_reads_incrementally(self):
        self.make_manager()
        task_id = self.start()["task"].id
        session = self.sessions[0]
        session.feed("hello ")
        self.manager.tick()
        session.feed("world")
        self.manager.tick()

        whole = self.manager.read_log(task_id, 0)
        self.assertTrue(whole["ok"])
        self.assertEqual(whole["data"], "hello world")
        self.assertEqual(whole["cursor"], 11)
        self.assertFalse(whole["truncated"])
        self.assertTrue(whole["alive"])

        session.feed("!")
        self.manager.tick()
        tail = self.manager.read_log(task_id, whole["cursor"])
        self.assertEqual(tail["data"], "!")
        self.assertEqual(tail["cursor"], 12)

    def test_log_truncation_keeps_tail(self):
        self.make_manager()
        task_id = self.start()["task"].id
        with mock.patch("project_harness.storage.CODING_TASK_LOG_MAX_BYTES", 50):
            self.store.append_coding_task_log(task_id, "a" * 30)
            self.store.append_coding_task_log(task_id, "b" * 30)
            self.store.append_coding_task_log(task_id, "c" * 30)
        log = self.manager.read_log(task_id, 0)
        self.assertTrue(log["truncated"])
        self.assertEqual(log["data"], "b" * 20 + "c" * 30)
        self.assertEqual(log["cursor"], 90)
        self.assertEqual(self.store.get_coding_task(task_id).log_size, 50)

    def test_log_file_lives_next_to_db_and_is_removed_on_delete(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.sessions[0].feed("hi")
        self.manager.tick()
        task = self.store.get_coding_task(task_id)
        log_file = Path(task.log_path)
        self.assertTrue(log_file.is_file())
        self.assertEqual(log_file.read_text(encoding="utf-8"), "hi")
        # 在数据库旁，不在业务项目文件夹里
        self.assertEqual(log_file.parent, self.tmp / "logs" / "test" / "coding_tasks")
        self.assertFalse((self.ws / ".pjm-harness").exists())
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertTrue(self.manager.delete_task(task_id)["ok"])
        self.assertFalse(log_file.exists())

    def test_read_log_unknown_task(self):
        self.make_manager()
        result = self.manager.read_log("nope", 0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "not_found")


class FinalizeTestCase(ManagerTestCase):
    def test_exit_zero_marks_succeeded(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.sessions[0].finish(0)
        self.manager.tick()
        task = self.store.get_coding_task(task_id)
        self.assertEqual(task.status, "succeeded")
        self.assertEqual(task.exit_code, 0)
        self.assertTrue(task.finished_at)
        self.assertFalse(self.manager.alive(task_id))

    def test_exit_nonzero_marks_failed(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.sessions[0].finish(3)
        self.manager.tick()
        task = self.store.get_coding_task(task_id)
        self.assertEqual(task.status, "failed")
        self.assertEqual(task.exit_code, 3)
        self.assertIn("3", task.error)
        self.assertTrue(task.finished_at)

    def test_on_task_succeeded_hook_only_on_success_and_cannot_break_finalize(self):
        calls = []
        self.make_manager()

        def hook(task):
            calls.append(task)
            raise RuntimeError("可选的联动回调出错了")

        self.manager.on_task_succeeded = hook
        failed_id = self.start()["task"].id
        self.sessions[0].finish(1)
        self.manager.tick()
        self.assertEqual(calls, [], "失败任务不应触发成功钩子")
        self.assertEqual(self.store.get_coding_task(failed_id).status, "failed")

        # 同工单终态后可重跑；成功时钩子被调用，异常被吞掉，排队唤起仍正常
        other = self.new_item("另一条")
        ok_id = self.start()["task"].id
        self.sessions[1].finish(0)
        self.manager.tick()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].id, ok_id)
        self.assertEqual(calls[0].status, "succeeded")
        self.assertEqual(calls[0].item_id, self.item.id)
        self.assertEqual(self.store.get_coding_task(ok_id).status, "succeeded")

        next_task = self.manager.start_task(
            other.id, "opencode", "再实现", workspace_path=str(self.ws)
        )
        self.assertTrue(next_task["ok"])
        self.assertEqual(next_task["task"].status, "running")
        self.sessions[2].finish(0)
        self.manager.tick()
        self.assertEqual(len(calls), 2, "钩子的异常不能影响后续任务收尾")
        self.assertEqual(calls[1].item_id, other.id)
        self.assertEqual(self.store.get_coding_task(next_task["task"].id).status, "succeeded")

    def test_cancel_running_interrupts_then_kills_after_grace(self):
        self.make_manager(cancel_grace=3.0)
        task_id = self.start()["task"].id
        session = self.sessions[0]
        result = self.manager.cancel_task(task_id)
        self.assertTrue(result["ok"])
        self.assertTrue(result.get("cancelling"))
        self.assertEqual(session.interrupts, 1)
        self.assertEqual(self.store.get_coding_task(task_id).status, "running")

        self.clock["now"] += 1.0
        self.manager.tick()
        self.assertFalse(session.closed)
        self.assertEqual(self.store.get_coding_task(task_id).status, "running")

        self.clock["now"] += 5.0
        self.manager.tick()
        self.assertTrue(session.closed)
        task = self.store.get_coding_task(task_id)
        self.assertEqual(task.status, "cancelled")
        self.assertTrue(task.finished_at)

    def test_cancel_where_process_exits_promptly_is_cancelled_not_failed(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.manager.cancel_task(task_id)
        self.sessions[0].finish(130)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(task_id).status, "cancelled")

    def test_timeout_marks_timeout_and_closes(self):
        self.make_manager(task_timeout=60.0)
        self.clock["now"] = time.time() + 7200
        task_id = self.start()["task"].id
        self.manager.tick()
        task = self.store.get_coding_task(task_id)
        self.assertEqual(task.status, "timeout")
        self.assertIn("超时", task.error)
        self.assertTrue(self.sessions[0].closed)

    def test_cancel_terminal_task_is_idempotent(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.sessions[0].finish(0)
        self.manager.tick()
        result = self.manager.cancel_task(task_id)
        self.assertTrue(result["ok"])
        self.assertTrue(result.get("already"))
        self.assertEqual(self.store.get_coding_task(task_id).status, "succeeded")

    def test_cancel_running_without_session_finalizes(self):
        self.make_manager()
        task = self.store.create_coding_task(
            self.item.id, self.project.id, "opencode", "x", str(self.ws), status="running"
        )
        result = self.manager.cancel_task(task.id)
        self.assertTrue(result["ok"])
        self.assertEqual(self.store.get_coding_task(task.id).status, "cancelled")


class ViewAndInputTestCase(ManagerTestCase):
    def test_minimize_and_attach_keep_running(self):
        self.make_manager()
        task_id = self.start()["task"].id
        minimized = self.manager.minimize_task(task_id)
        self.assertTrue(minimized["ok"])
        self.assertEqual(minimized["task"].view_mode, "minimized")
        self.assertEqual(minimized["task"].status, "running")
        attached = self.manager.attach_task(task_id, "window")
        self.assertEqual(attached["task"].view_mode, "window")
        self.assertEqual(attached["task"].status, "running")
        self.assertTrue(self.manager.alive(task_id))

    def test_view_mode_rejects_unknown_task(self):
        self.make_manager()
        result = self.manager.set_view_mode("nope", "window")
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "not_found")

    def test_write_input_and_resize_forwarded(self):
        self.make_manager()
        task_id = self.start()["task"].id
        session = self.sessions[0]
        self.assertTrue(self.manager.write_input(task_id, "y\r")["ok"])
        self.assertEqual(session.writes, ["y\r"])
        self.assertTrue(self.manager.resize_task(task_id, 100, 40)["ok"])
        self.assertEqual(session.resized, [(100, 40)])

    def test_write_after_session_ended_reports_not_found(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.sessions[0].finish(0)
        self.manager.tick()
        result = self.manager.write_input(task_id, "x")
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "not_found")

    def test_delete_active_and_unknown(self):
        self.make_manager()
        task_id = self.start()["task"].id
        self.assertFalse(self.manager.delete_task(task_id)["ok"])
        self.manager.cancel_task(task_id)
        self.clock["now"] += 10
        self.manager.tick()
        self.assertTrue(self.manager.delete_task(task_id)["ok"])
        unknown = self.manager.delete_task("nope")
        self.assertEqual(unknown["kind"], "not_found")


class RecoveryTestCase(ManagerTestCase):
    def test_reconcile_marks_leftover_running_as_lost(self):
        self.make_manager()
        leftover = self.store.create_coding_task(
            self.item.id, self.project.id, "opencode", "x", str(self.ws), status="running"
        )
        self.assertEqual(self.manager.reconcile(), 1)
        task = self.store.get_coding_task(leftover.id)
        self.assertEqual(task.status, "lost")
        self.assertIn("应用退出", task.error)

    def test_shutdown_closes_sessions_and_marks_lost(self):
        manager = self.make_manager()
        task_id = self.start()["task"].id
        self.assertEqual(manager.shutdown(), 1)
        self.assertTrue(self.sessions[0].closed)
        self.assertEqual(self.store.get_coding_task(task_id).status, "lost")


@unittest.skipUnless(terminal.available(), "需要 Windows 10+ 与 pywinpty")
class RealPtyTestCase(ManagerTestCase):
    def test_real_pty_runs_to_success_with_log(self):
        def spawn(argv, cwd):
            return terminal.spawn(argv, cwd)

        def resolve(tool_key, prompt):
            return {
                "ok": True,
                "exe": sys.executable,
                "argv": [sys.executable, "-c", "print('hello-pty')"],
            }

        manager = CodingTaskManager(
            self.store, spawn=spawn, resolve=resolve, autostart=False,
            poll_interval=0.05, task_timeout=60.0,
        )
        self.addCleanup(manager.shutdown)
        result = manager.start_task(
            self.item.id, "opencode", "x", workspace_path=str(self.ws)
        )
        self.assertTrue(result["ok"])
        task_id = result["task"].id
        deadline = time.time() + 20
        while time.time() < deadline:
            manager.tick()
            if not self.store.get_coding_task(task_id).active:
                break
            time.sleep(0.05)
        task = self.store.get_coding_task(task_id)
        self.assertEqual(task.status, "succeeded")
        self.assertEqual(task.exit_code, 0)
        self.assertGreater(task.pid, 0)
        log = manager.read_log(task_id, 0)
        self.assertIn("hello-pty", log["data"])
        self.assertGreater(log["cursor"], 0)



SID_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SID_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


class AtomCodeBindTestCase(ManagerTestCase):
    """只追踪由本管理器启动的 atomcode 任务；外部手动开的会话一律不认领。"""

    def setUp(self):
        super().setUp()
        self.agent_root = self.tmp / "atomcode" / "sessions"
        self.agent_root.mkdir(parents=True)
        self.sessions_dir_in_spawn = None

    def make_atom_manager(self, on_spawn=None, **kwargs):
        def spawn(argv, cwd):
            session = FakeSession(pid=5000 + len(self.sessions))
            self.sessions.append(session)
            self.spawned.append((list(argv), Path(cwd)))
            if on_spawn is not None:
                on_spawn(argv, session)
            return session

        def resolve(tool_key, prompt):
            exe = "atomcode" if tool_key == "atomcode" else "opencode"
            if tool_key not in ("atomcode", "opencode"):
                return {"ok": False, "error": "未知工具"}
            return {"ok": True, "exe": exe, "argv": [exe, "-p", prompt]}

        self.manager = CodingTaskManager(
            self.store, spawn=spawn, resolve=resolve, autostart=False,
            now_fn=lambda: self.clock["now"],
            agent_sessions_dir=self.agent_root, **kwargs,
        )
        self.addCleanup(self.manager.shutdown)
        return self.manager

    def write_agent_session(self, sid, prompt, ws=None):
        folder = self.agent_root / "0123456789abcdef"
        folder.mkdir(parents=True, exist_ok=True)
        meta = {
            "v": 1, "id": sid, "name": "atom-" + sid[:4],
            "working_dir": str(ws if ws is not None else self.ws),
            "created_at": 1789868492408, "updated_at": 1789868492408, "turn_count": 1,
        }
        (folder / f"{sid}.index").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        events = [
            {"header": {"version": 15, "id": sid}},
            {"seq": 1, "at": 1, "event": {"kind": "turn_start", "turn": 1}},
            {"seq": 2, "at": 2, "event": {"kind": "user_message", "turn": 1, "text": prompt}},
            {"seq": 3, "at": 3, "event": {
                "kind": "assistant_message", "turn": 1, "round": 1, "text": "已经开始处理",
            }},
        ]
        (folder / f"{sid}.events").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in events) + "\n", encoding="utf-8"
        )
        (folder / f"{sid}.todos").write_text(json.dumps({
            "todos": [{"content": "改代码", "status": "completed"}]
        }, ensure_ascii=False), encoding="utf-8")
        return folder

    def test_atomcode_launch_binds_new_session_and_exposes_progress(self):
        prompt = "请按下面的工单完成开发：\n\n工单：REQ-001 用户登录"
        self.make_atom_manager(on_spawn=lambda argv, s: self.write_agent_session(SID_A, prompt))
        result = self.start(tool_key="atomcode", prompt=prompt)
        self.assertTrue(result["ok"])
        task_id = result["task"].id
        self.assertEqual(result["task"].agent_session_id, "")  # 落库时还没扫到新会话
        self.assertNotEqual(result["task"].session_id, SID_A)  # 内部 PTY session_id 不被覆盖

        self.manager.tick()
        bound = self.manager.get_task(task_id)
        self.assertEqual(bound.agent_session_id, SID_A)
        self.assertEqual(bound.session_id, result["task"].session_id)

        log = self.manager.read_log(task_id)
        self.assertIn("agent_progress", log)
        progress = log["agent_progress"]
        self.assertIsNotNone(progress)
        self.assertEqual(progress["session_id"], SID_A)
        self.assertEqual(progress["todo_total"], 1)
        self.assertEqual(progress["todo_done"], 1)
        self.assertEqual(progress["last_assistant"], "已经开始处理")
        # 已绑定后不再出现在待认领表里
        self.assertEqual(self.manager._unbound_agent, {})

    def test_external_or_mismatched_atomcode_sessions_are_never_tracked(self):
        prompt = "请实现登录功能（harness 任务）"
        # spawn 时不创建会话，模拟之后用户在别处手动开的 AtomCode 会话
        self.make_atom_manager()
        result = self.start(tool_key="atomcode", prompt=prompt)
        task_id = result["task"].id
        # 同目录下用户手动开的会话：prompt 与本次任务不同，绝不能认领
        self.write_agent_session(SID_B, "用户手动开的另一段对话")
        self.manager.tick()
        self.assertEqual(self.manager.get_task(task_id).agent_session_id, "")
        self.assertIsNone(self.manager.read_log(task_id)["agent_progress"])

    def test_preexisting_snapshot_session_with_same_prompt_not_stolen(self):
        prompt = "完全相同的提示词文本"
        self.write_agent_session(SID_OLD_VAL, prompt)  # 启动前已存在
        self.make_atom_manager(on_spawn=lambda argv, s: None)
        result = self.start(tool_key="atomcode", prompt=prompt)
        self.manager.tick()
        self.assertEqual(self.manager.get_task(result["task"].id).agent_session_id, "")

    def test_non_atomcode_tool_never_binds_even_if_session_appears(self):
        prompt = "非 atomcode 任务"
        self.make_atom_manager(on_spawn=lambda argv, s: self.write_agent_session(SID_A, prompt))
        result = self.start(tool_key="opencode", prompt=prompt)
        self.manager.tick()
        task_id = result["task"].id
        self.assertEqual(self.manager.get_task(task_id).agent_session_id, "")
        self.assertIsNone(self.manager.read_log(task_id)["agent_progress"])

    def test_short_task_finishing_within_first_tick_still_binds_before_finalize(self):
        prompt = "跑一下很快就退出的任务"
        def on_spawn(argv, session):
            self.write_agent_session(SID_B, prompt)
            session.feed("done\n")
            session.finish(0)

        self.make_atom_manager(on_spawn=on_spawn)
        result = self.start(tool_key="atomcode", prompt=prompt)
        self.manager.tick()  # 这一 tick 内进程结束并 finalize
        bound = self.manager.get_task(result["task"].id)
        self.assertEqual(bound.status, "succeeded")
        self.assertEqual(bound.agent_session_id, SID_B)
        self.assertIsNotNone(self.manager.read_log(bound.id)["agent_progress"])


SID_OLD_VAL = "99999999-9999-4999-8999-999999999999"


if __name__ == "__main__":
    unittest.main()
