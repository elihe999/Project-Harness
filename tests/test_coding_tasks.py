#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M1 数据层：自动 vibe coding 执行任务的表结构、不变量、状态机与启动恢复。

不变量（由部分唯一索引兜底，不依赖应用层检查顺序）：
- 同一工单最多一条活跃任务（queued / running），重复点击直接拒绝；
- 同一工作区文件夹（norm_path）最多一条 running 任务，冲突交给调用方排队；
- 终态任务可以有多条，重跑时 attempt 递增。
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from project_harness.models import (
    CODING_TASK_ACTIVE_STATUSES,
    CODING_TASK_TERMINAL_STATUSES,
    CODING_TASK_VIEW_MODES,
    CodingTask,
)
from project_harness.storage import (
    ActiveCodingTaskError,
    NotFoundError,
    Store,
    ValidationError,
    WorkspaceBusyError,
    normalize_workspace_path,
)


def scalar(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def index_sql(db_path, name):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
        ).fetchone()
        return row[0] if row else ""
    finally:
        conn.close()


class CodingTaskStoreTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db_path = self.tmp / "test.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("演示项目")
        self.item = self.store.create_work_item(self.project.id, "用户登录")
        self.ws = str(self.tmp / "ws")

    def new_item(self, title="另一条工单"):
        return self.store.create_work_item(self.project.id, title)

    def make(self, item=None, ws=None, **kwargs):
        return self.store.create_coding_task(
            (item or self.item).id, self.project.id, "opencode",
            workspace_path=ws if ws is not None else self.ws, **kwargs,
        )


class SchemaTestCase(CodingTaskStoreTestCase):
    def test_table_columns(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(coding_tasks)")}
            ddl = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'coding_tasks'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(columns, {
            "id", "item_id", "project_id", "tool_key", "prompt", "norm_path",
            "status", "view_mode", "session_id", "pid", "attempt", "exit_code",
            "log_path", "log_size", "log_dropped", "error", "started_at", "finished_at",
            "created_at", "updated_at", "agent_session_id",
        })
        self.assertIn("ON DELETE CASCADE", ddl)

    def test_partial_unique_indexes(self):
        """两条不变量都由 SQLite 部分唯一索引兜底。"""
        item_sql = index_sql(self.db_path, "idx_coding_tasks_active_item")
        path_sql = index_sql(self.db_path, "idx_coding_tasks_running_path")
        self.assertIn("CREATE UNIQUE INDEX", item_sql)
        self.assertIn("WHERE status IN ('queued', 'running')", item_sql)
        self.assertIn("CREATE UNIQUE INDEX", path_sql)
        self.assertIn("WHERE status = 'running'", path_sql)

    def test_normalize_workspace_path(self):
        base = normalize_workspace_path(self.ws)
        self.assertEqual(base, normalize_workspace_path(self.ws + "/"))
        self.assertEqual(base, normalize_workspace_path(self.ws.replace("\\", "/")))
        self.assertEqual(base, normalize_workspace_path(self.ws + "/./sub/.."))
        self.assertEqual(base, normalize_workspace_path(base.upper()))
        self.assertEqual("", normalize_workspace_path("  "))
        self.assertNotEqual(base, normalize_workspace_path(str(self.tmp / "other")))


class AgentSessionFieldTestCase(CodingTaskStoreTestCase):
    def test_default_and_update_and_terminal_write_allowed(self):
        task = self.store.create_coding_task(
            self.item.id, self.project.id, "atomcode", prompt="实现登录",
            workspace_path=self.ws, status="running",
        )
        self.assertEqual(task.agent_session_id, "")
        sid = "11111111-1111-4111-8111-111111111111"
        updated = self.store.update_coding_task(task.id, agent_session_id=f"  {sid}  ")
        self.assertEqual(updated.agent_session_id, sid)

        finished = self.store.finish_coding_task(task.id, "succeeded", exit_code=0)
        # 任务已进终态后，收尾阶段晚到的会话绑定仍允许补写，且不改状态 / finished_at
        other_sid = "22222222-2222-4222-8222-222222222222"
        late = self.store.update_coding_task(task.id, agent_session_id=other_sid)
        self.assertEqual(late.agent_session_id, other_sid)
        self.assertEqual(late.status, "succeeded")
        self.assertEqual(late.finished_at, finished.finished_at)

    def test_legacy_db_migration_adds_column(self):
        task = self.store.create_coding_task(
            self.item.id, self.project.id, "atomcode", workspace_path=self.ws
        )
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("ALTER TABLE coding_tasks DROP COLUMN agent_session_id")
            conn.commit()
        finally:
            conn.close()
        self.store.close()
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        reloaded = self.store.get_coding_task(task.id)
        self.assertEqual(reloaded.agent_session_id, "")
        bound = self.store.update_coding_task(task.id, agent_session_id="uuid-1")
        self.assertEqual(bound.agent_session_id, "uuid-1")


class CreateTestCase(CodingTaskStoreTestCase):
    def test_defaults(self):
        task = self.make(prompt="做个登录页")
        self.assertIsInstance(task, CodingTask)
        self.assertEqual(task.status, "queued")
        self.assertEqual(task.status_label, "排队中")
        self.assertEqual(task.view_mode, "embedded")
        self.assertEqual(task.tool_key, "opencode")
        self.assertEqual(task.prompt, "做个登录页")
        self.assertEqual(task.attempt, 1)
        self.assertEqual(task.norm_path, normalize_workspace_path(self.ws))
        self.assertTrue(task.active)
        self.assertIsNone(task.exit_code)
        self.assertEqual(task.started_at, "")
        self.assertTrue(task.created_at and task.updated_at)

    def test_running_task_records_started_at(self):
        task = self.make(status="running", session_id="sess-1", pid=4321)
        self.assertEqual(task.status, "running")
        self.assertEqual(task.session_id, "sess-1")
        self.assertEqual(task.pid, 4321)
        self.assertTrue(task.started_at)

    def test_invalid_initial_status_and_view(self):
        with self.assertRaises(ValidationError):
            self.make(status="succeeded")
        with self.assertRaises(ValidationError):
            self.make(view_mode="floating")

    def test_project_mismatch_rejected(self):
        other = self.store.create_project("别的项目")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_coding_task(
                self.item.id, other.id, "opencode", workspace_path=self.ws
            )
        self.assertEqual(ctx.exception.field, "project_id")

    def test_empty_tool_rejected(self):
        with self.assertRaises(ValidationError):
            self.store.create_coding_task(self.item.id, self.project.id, "  ")


class ActiveItemConstraintTestCase(CodingTaskStoreTestCase):
    def test_second_click_while_running_is_rejected(self):
        first = self.make(status="running")
        with self.assertRaises(ActiveCodingTaskError) as ctx:
            self.make(status="running")
        self.assertEqual(ctx.exception.task_id, first.id)
        self.assertEqual(scalar(self.db_path, "SELECT COUNT(*) FROM coding_tasks"), 1)

    def test_queued_counts_as_active(self):
        """排队中也算「执行中」：再点一次不能堆出第二条队列。"""
        first = self.make()
        with self.assertRaises(ActiveCodingTaskError) as ctx:
            self.make()
        self.assertEqual(ctx.exception.task_id, first.id)
        self.assertEqual(len(self.store.list_coding_tasks(item_id=self.item.id)), 1)

    def test_item_constraint_beats_workspace_constraint(self):
        """工单级约束优先：换成另一个文件夹也不允许同工单的第二条活跃任务。"""
        self.make(status="running", ws=self.ws)
        with self.assertRaises(ActiveCodingTaskError):
            self.make(status="running", ws=str(self.tmp / "another"))

    def test_terminal_allows_rerun_with_incremented_attempt(self):
        first = self.make(status="running")
        self.store.finish_coding_task(first.id, "succeeded", exit_code=0)
        second = self.make(status="running")
        self.assertEqual(second.attempt, 2)
        self.store.finish_coding_task(second.id, "cancelled")
        third = self.make()
        self.assertEqual(third.attempt, 3)
        history = self.store.list_coding_tasks(item_id=self.item.id)
        self.assertEqual(len(history), 3)
        self.assertEqual([t.attempt for t in history], [3, 2, 1])
        self.assertEqual([t.status for t in history], ["queued", "cancelled", "succeeded"])

    def test_partial_index_blocks_concurrent_insert(self):
        """绕过应用层直接插第二条活跃，SQLite 也会挡住。"""
        first = self.make(status="running")
        conn = sqlite3.connect(str(self.db_path))
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO coding_tasks (id, item_id, project_id, tool_key, status, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, 'running', 't', 't')",
                    ("other-task", first.item_id, first.project_id, "aider"),
                )
        finally:
            conn.close()


class WorkspaceConstraintTestCase(CodingTaskStoreTestCase):
    def test_same_normalized_folder_rejects_second_running(self):
        first = self.make(status="running")
        variant = self.ws.replace("\\", "/").upper() + "/./sub/.."
        with self.assertRaises(WorkspaceBusyError) as ctx:
            self.make(item=self.new_item(), ws=variant, status="running")
        self.assertEqual(ctx.exception.task_id, first.id)
        self.assertEqual(ctx.exception.norm_path, first.norm_path)

    def test_queued_in_busy_workspace_is_allowed(self):
        """folder 冲突不拒绝，交给调用方排进 queued（同工单约束仍生效）。"""
        self.make(status="running")
        queued = self.make(item=self.new_item(), status="queued")
        self.assertEqual(queued.status, "queued")
        self.assertEqual(len(self.store.queued_coding_tasks()), 1)

    def test_different_folders_can_run_together(self):
        self.make(status="running", ws=self.ws)
        other = self.make(item=self.new_item(), ws=str(self.tmp / "other"), status="running")
        self.assertEqual(other.status, "running")
        self.assertEqual(scalar(self.db_path, "SELECT COUNT(*) FROM coding_tasks WHERE status='running'"), 2)

    def test_partial_index_blocks_second_running_in_same_folder(self):
        first = self.make(status="running")
        conn = sqlite3.connect(str(self.db_path))
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO coding_tasks (id, item_id, project_id, tool_key, norm_path, "
                    "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'running', 't', 't')",
                    ("another-task", self.new_item().id, self.project.id, "aider", first.norm_path),
                )
        finally:
            conn.close()


class StateMachineTestCase(CodingTaskStoreTestCase):
    def test_queued_to_running(self):
        task = self.make()
        moved = self.store.update_coding_task(task.id, status="running", session_id="s1")
        self.assertEqual(moved.status, "running")
        self.assertEqual(moved.session_id, "s1")
        self.assertTrue(moved.started_at)

    def test_running_cannot_go_back_to_queued(self):
        task = self.make(status="running")
        with self.assertRaises(ValidationError) as ctx:
            self.store.update_coding_task(task.id, status="queued")
        self.assertEqual(ctx.exception.field, "status")

    def test_terminal_is_final(self):
        task = self.make(status="running")
        self.store.finish_coding_task(task.id, "failed", exit_code=2, error="构建失败")
        done = self.store.get_coding_task(task.id)
        self.assertEqual((done.status, done.exit_code, done.error), ("failed", 2, "构建失败"))
        self.assertTrue(done.finished_at)
        with self.assertRaises(ValidationError):
            self.store.update_coding_task(task.id, status="running")
        with self.assertRaises(ValidationError):
            self.store.finish_coding_task(task.id, "succeeded")

    def test_unknown_status_rejected(self):
        task = self.make()
        with self.assertRaises(ValidationError):
            self.store.update_coding_task(task.id, status="paused")

    def test_view_mode_is_orthogonal_to_status(self):
        task = self.make(status="running")
        for view in CODING_TASK_VIEW_MODES:
            changed = self.store.update_coding_task(task.id, view_mode=view)
            self.assertEqual(changed.view_mode, view)
            self.assertEqual(changed.status, "running")
        self.assertTrue(self.store.get_coding_task(task.id).active)
        with self.assertRaises(ValidationError):
            self.store.update_coding_task(task.id, view_mode="floating")

    def test_update_rejects_unknown_field(self):
        task = self.make()
        with self.assertRaises(ValueError):
            self.store.update_coding_task(task.id, attempt=9)


class RecoveryAndQueryTestCase(CodingTaskStoreTestCase):
    def test_interrupt_marks_active_as_lost(self):
        running = self.make(status="running")
        queued = self.make(item=self.new_item(), ws=str(self.tmp / "other"))
        done = self.make(item=self.new_item("第三条"), ws=str(self.tmp / "third"), status="running")
        self.store.finish_coding_task(done.id, "succeeded")
        self.assertEqual(self.store.interrupt_running_coding_tasks(), 2)
        for task in (running, queued):
            lost = self.store.get_coding_task(task.id)
            self.assertEqual(lost.status, "lost")
            self.assertIn("应用退出", lost.error)
            self.assertTrue(lost.finished_at)
        self.assertEqual(self.store.get_coding_task(done.id).status, "succeeded")
        # 中断后可以重跑
        self.assertEqual(self.make(status="running").attempt, 2)

    def test_queued_fifo_order(self):
        tasks = [self.make(item=self.new_item(f"工单{i}"), ws=str(self.tmp / f"w{i}")) for i in range(3)]
        self.assertEqual([t.id for t in self.store.queued_coding_tasks()], [t.id for t in tasks])

    def test_list_filters(self):
        first = self.make(status="running")
        self.store.finish_coding_task(first.id, "succeeded")
        second = self.make()
        self.assertEqual(len(self.store.list_coding_tasks(item_id=self.item.id)), 2)
        self.assertEqual(
            [t.id for t in self.store.list_coding_tasks(active_only=True)], [second.id]
        )
        self.assertEqual(
            [t.id for t in self.store.list_coding_tasks(status="succeeded")], [first.id]
        )
        self.assertEqual(len(self.store.list_coding_tasks(project_id=self.project.id, limit=1)), 1)

    def test_cascade_delete(self):
        task = self.make(status="running")
        self.store.purge_work_item(self.item.id)
        self.assertEqual(scalar(self.db_path, "SELECT COUNT(*) FROM coding_tasks"), 0)
        item2 = self.new_item("第四条")
        self.make(item=item2, ws=str(self.tmp / "w4"), status="running")
        self.store.delete_project(self.project.id)
        self.assertEqual(scalar(self.db_path, "SELECT COUNT(*) FROM coding_tasks"), 0)

    def test_delete_only_terminal(self):
        running = self.make(status="running")
        with self.assertRaises(ValidationError):
            self.store.delete_coding_task(running.id)
        self.store.finish_coding_task(running.id, "cancelled")
        self.store.delete_coding_task(running.id)
        with self.assertRaises(NotFoundError):
            self.store.get_coding_task(running.id)

    def test_enums_are_consistent(self):
        self.assertEqual(set(CODING_TASK_ACTIVE_STATUSES), {"queued", "running"})
        self.assertEqual(
            len(CODING_TASK_ACTIVE_STATUSES) + len(CODING_TASK_TERMINAL_STATUSES), 7
        )


class CodingTaskLogTestCase(CodingTaskStoreTestCase):
    def log_path(self, task_id):
        return self.tmp / "logs" / "test" / "coding_tasks" / f"{task_id}.log"

    def test_log_written_to_file_and_cursor_is_absolute_bytes(self):
        task = self.make()
        first = self.store.append_coding_task_log(task.id, "你好 ")
        self.assertEqual(first["cursor"], len("你好 ".encode("utf-8")))
        self.assertEqual(first["log_size"], len("你好 ".encode("utf-8")))
        self.assertFalse(first["truncated"])
        path = self.log_path(task.id)
        self.assertEqual(path.read_text(encoding="utf-8"), "你好 ")
        saved = self.store.get_coding_task(task.id)
        self.assertEqual(saved.log_path, str(path))
        self.assertEqual(saved.log_size, first["log_size"])
        self.assertEqual(saved.log_dropped, 0)
        # 按字节游标只取新增部分，多字节字符不被劈开
        chunk = self.store.read_coding_task_log(task.id, first["cursor"])
        self.assertEqual(chunk["data"], "")
        self.assertEqual(chunk["cursor"], first["cursor"])
        second = self.store.append_coding_task_log(task.id, "世界")
        tail = self.store.read_coding_task_log(task.id, first["cursor"])
        self.assertEqual(tail["data"], "世界")
        self.assertEqual(tail["cursor"], second["cursor"])
        whole = self.store.read_coding_task_log(task.id, 0)
        self.assertEqual(whole["data"], "你好 世界")
        self.assertFalse(whole["truncated"])

    def test_log_truncation_keeps_tail_and_absolute_cursor(self):
        task = self.make()
        with mock.patch("project_harness.storage.CODING_TASK_LOG_MAX_BYTES", 50):
            self.store.append_coding_task_log(task.id, "a" * 30)
            second = self.store.append_coding_task_log(task.id, "b" * 30)
        self.assertTrue(second["truncated"])
        self.assertEqual(second["cursor"], 60)
        self.assertEqual(second["log_size"], 50)
        self.assertEqual(self.log_path(task.id).read_bytes(), b"a" * 20 + b"b" * 30)
        saved = self.store.get_coding_task(task.id)
        self.assertEqual(saved.log_dropped, 10)
        # 用旧游标（落在被裁掉的区间里）读取：从当前保留的开头给起
        old = self.store.read_coding_task_log(task.id, 5)
        self.assertTrue(old["truncated"])
        self.assertEqual(old["data"], "a" * 20 + "b" * 30)
        self.assertEqual(old["cursor"], 60)
        # 追平游标后再读为空
        self.assertEqual(self.store.read_coding_task_log(task.id, 60)["data"], "")

    def test_delete_removes_log_file_and_startup_purges_orphans(self):
        task = self.make()
        self.store.append_coding_task_log(task.id, "output")
        path = self.log_path(task.id)
        self.assertTrue(path.is_file())
        self.store.finish_coding_task(task.id, "succeeded")
        self.store.delete_coding_task(task.id)
        self.assertFalse(path.exists())
        # 残留文件（比如库被别的进程恢复过）在下次打开时清掉
        orphan = self.log_path("orphan")
        orphan.write_text("stale", encoding="utf-8")
        self.store.close()
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.assertFalse(orphan.exists())

    def test_migration_exports_legacy_log_table_to_file(self):
        task = self.make()
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executescript(
                "CREATE TABLE coding_task_logs (task_id TEXT NOT NULL, seq INTEGER NOT NULL, "
                "chunk TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, PRIMARY KEY (task_id, seq));"
            )
            conn.execute(
                "INSERT INTO coding_task_logs VALUES (?, 1, ?, 'now')", (task.id, "第一段")
            )
            conn.execute(
                "INSERT INTO coding_task_logs VALUES (?, 2, ?, 'now')", (task.id, "第二段")
            )
            conn.commit()
        finally:
            conn.close()
        self.store.close()
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        saved = self.store.get_coding_task(task.id)
        self.assertEqual(saved.log_size, len("第一段第二段".encode("utf-8")))
        self.assertEqual(self.log_path(task.id).read_text(encoding="utf-8"), "第一段第二段")
        self.assertEqual(scalar(
            self.db_path,
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='coding_task_logs'",
        ), 0)


class VerificationAutoRunTestCase(unittest.TestCase):
    """验收命令自动执行开关与运行记录触发来源。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "verify.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("验收项目")
        self.item = self.store.create_work_item(self.project.id, "实现登录")

    def test_auto_run_defaults_false_and_persists(self):
        v = self.store.get_item_verification(self.item.id)
        self.assertFalse(v.auto_run)
        v = self.store.save_item_verification(
            self.item.id, command="python -m pytest", auto_run=True,
        )
        self.assertTrue(v.auto_run)
        # 回填执行结果时不能把开关冲掉
        v = self.store.save_item_verification(self.item.id, last_result="passed")
        self.assertTrue(v.auto_run)
        self.assertEqual(v.command, "python -m pytest")
        v = self.store.save_item_verification(self.item.id, auto_run=False)
        self.assertFalse(v.auto_run)
        with self.assertRaises(ValidationError):
            self.store.save_item_verification(self.item.id, auto_run="maybe")

    def test_coding_max_running_setting_is_validated(self):
        """并发上限是设置项：1–8 的整数，非法值拒绝，空串＝恢复默认。"""
        self.assertNotIn("coding_max_running", self.store.get_settings())
        self.store.set_setting("coding_max_running", "4")
        self.assertEqual(self.store.get_settings()["coding_max_running"], "4")
        for bad in ("9", "0", "abc", "-1", "2.5"):
            with self.assertRaises(ValidationError):
                self.store.set_setting("coding_max_running", bad)
        self.assertEqual(self.store.get_settings()["coding_max_running"], "4")
        # 空串＝清除这一项，回到默认
        self.store.set_setting("coding_max_running", "")
        self.assertNotIn("coding_max_running", self.store.get_settings())

    def test_item_run_trigger_default_and_auto(self):
        manual = self.store.append_item_run(self.item.id, "verify", result="passed")
        self.assertEqual(manual.trigger, "manual")
        auto = self.store.append_item_run(
            self.item.id, "verify", result="passed", trigger="auto",
        )
        self.assertEqual(auto.trigger, "auto")
        self.assertEqual(
            [r.trigger for r in self.store.list_item_runs(self.item.id)],
            ["auto", "manual"],
        )
        with self.assertRaises(ValidationError):
            self.store.append_item_run(self.item.id, "verify", trigger="cron")

    def test_migration_adds_columns_to_legacy_db(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executescript(
                "DROP TABLE item_verifications; DROP TABLE item_runs;"
                "CREATE TABLE item_verifications ("
                " item_id TEXT PRIMARY KEY, command TEXT NOT NULL DEFAULT '',"
                " runner TEXT NOT NULL DEFAULT '', last_result TEXT NOT NULL DEFAULT '',"
                " last_run_at TEXT NOT NULL DEFAULT '');"
                "CREATE TABLE item_runs ("
                " id TEXT PRIMARY KEY, item_id TEXT NOT NULL, kind TEXT NOT NULL,"
                " snapshot TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '',"
                " elapsed_ms INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);"
            )
            conn.commit()
        finally:
            conn.close()
        self.store.close()
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.assertFalse(self.store.get_item_verification(self.item.id).auto_run)
        self.store.save_item_verification(self.item.id, command="python -m pytest")
        run = self.store.append_item_run(self.item.id, "verify", result="passed")
        self.assertEqual(run.trigger, "manual")
        legacy = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(legacy.execute(
                "SELECT auto_run FROM item_verifications WHERE item_id = ?", (self.item.id,)
            ).fetchone(), (0,))
        finally:
            legacy.close()


if __name__ == "__main__":
    unittest.main()
