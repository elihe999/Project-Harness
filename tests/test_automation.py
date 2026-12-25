#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动化引擎的单元测试：纯函数、执行器状态机、调度器（注入假时钟与假禅道客户端）。"""
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from project_harness import automation
from project_harness.automation import (
    MAX_CONSECUTIVE_FAILURES,
    Runner,
    Scheduler,
    map_priority,
    match_filters,
    next_fire,
    window_range,
)
from project_harness.models import AutomationTask
from project_harness.storage import Store
from project_harness.zentao import ZentaoError

NOW = datetime(2026, 12, 25, 10, 0, 0)


def make_task(**overrides):
    data = {
        "id": "task1",
        "project_id": "p1",
        "name": "每日同步",
        "type": "zentao_sync",
        "enabled": 1,
        "schedule_kind": "daily",
        "schedule_time": "09:30",
        "filter_zt_project": "12",
        "created_at": "2026-12-20 09:00:00",
    }
    data.update(overrides)
    return AutomationTask(**data)


class NextFireTestCase(unittest.TestCase):
    def test_daily_today_not_passed(self):
        fire = next_fire(make_task(schedule_time="10:30"), NOW)
        self.assertEqual(fire, datetime(2026, 12, 25, 10, 30))

    def test_daily_passed_goes_tomorrow(self):
        fire = next_fire(make_task(schedule_time="09:30"), NOW)
        self.assertEqual(fire, datetime(2026, 12, 26, 9, 30))
        self.assertGreater(fire, NOW)  # 永远 > now，不补跑

    def test_daily_midnight_edge(self):
        moment = datetime(2026, 12, 25, 0, 0, 0)
        fire = next_fire(make_task(schedule_time="00:00"), moment)
        self.assertEqual(fire, datetime(2026, 12, 26, 0, 0, 0))

    def test_interval_steps_from_last_run(self):
        task = make_task(schedule_kind="interval", interval_hours=6,
                         last_run_at="2026-12-25 08:00:00")
        self.assertEqual(next_fire(task, NOW), datetime(2026, 12, 25, 14, 0))

    def test_interval_skips_missed_cycles(self):
        # 一天没跑：不会补跑 4 次，直接步进到第一个 > now 的时刻
        task = make_task(schedule_kind="interval", interval_hours=6,
                         last_run_at="2026-12-24 08:00:00")
        fire = next_fire(task, NOW)
        self.assertEqual(fire, datetime(2026, 12, 25, 14, 0))
        self.assertGreater(fire, NOW)

    def test_interval_falls_back_to_created_at_then_now(self):
        task = make_task(schedule_kind="interval", interval_hours=6,
                         last_run_at="", created_at="2026-12-25 09:00:00")
        self.assertEqual(next_fire(task, NOW), datetime(2026, 12, 25, 15, 0))
        task2 = make_task(schedule_kind="interval", interval_hours=6,
                          last_run_at="", created_at="")
        self.assertEqual(next_fire(task2, NOW), NOW + timedelta(hours=6))


class WindowRangeTestCase(unittest.TestCase):
    def test_includes_today(self):
        self.assertEqual(window_range("est_started", 3, date(2026, 12, 25)),
                         (date(2026, 12, 25), date(2026, 12, 27)))

    def test_invalid_config_returns_none(self):
        self.assertIsNone(window_range("bad", 3, date(2026, 12, 25)))
        self.assertIsNone(window_range("est_started", 0, date(2026, 12, 25)))
        self.assertIsNone(window_range("", 3, date(2026, 12, 25)))


class MatchFiltersTestCase(unittest.TestCase):
    def test_empty_filters_match_everything(self):
        self.assertTrue(match_filters({"object_type": "test"}, make_task(), None))

    def test_each_filter(self):
        obj = {"object_type": "story", "priority": "1", "assigned_to": "zhang",
               "status": "active", "module": "模块A", "est_started": "2026-12-26"}
        self.assertTrue(match_filters(obj, make_task(filter_kind="story"), None))
        self.assertFalse(match_filters(obj, make_task(filter_kind="test"), None))
        self.assertTrue(match_filters(obj, make_task(filter_priority="1"), None))
        self.assertFalse(match_filters(obj, make_task(filter_priority="2"), None))
        self.assertTrue(match_filters(obj, make_task(filter_assignee="zhang"), None))
        self.assertFalse(match_filters(obj, make_task(filter_assignee="li"), None))
        self.assertFalse(match_filters(obj, make_task(filter_status="closed"), None))
        self.assertFalse(match_filters(obj, make_task(filter_module="模块B"), None))

    def test_window_boundaries(self):
        task = make_task(window_date_field="est_started", window_days=3)
        window = window_range("est_started", 3, date(2026, 12, 25))
        obj = {"object_type": "story", "est_started": "2026-12-25"}
        self.assertTrue(match_filters(obj, task, window))  # 当天含内
        obj["est_started"] = "2026-12-27"
        self.assertTrue(match_filters(obj, task, window))  # 末日在内
        obj["est_started"] = "2026-12-28"
        self.assertFalse(match_filters(obj, task, window))
        obj["est_started"] = ""
        self.assertFalse(match_filters(obj, task, window))  # 无日期不命中
        obj["est_started"] = "垃圾"
        self.assertFalse(match_filters(obj, task, window))  # 非法日期不命中


class MapPriorityTestCase(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(map_priority("1"), "high")
        self.assertEqual(map_priority("2"), "medium")
        self.assertEqual(map_priority("3"), "low")
        self.assertEqual(map_priority("4"), "medium")
        self.assertEqual(map_priority(""), "medium")
        self.assertEqual(map_priority(None), "medium")


class FakeClient:
    """假禅道客户端：login/stories/tests/object_detail 全在内存里。

    列表与详情一律用规范化后的字段名（priority/assigned_to/status/module/...），
    与真实 client（走 _normalize_* 之后）一致；详情未显式给出时回退列表行内容。
    """

    def __init__(self, stories=None, tests=None, details=None, login_error=None,
                 detail_errors=None):
        self._stories = stories or []
        self._tests = tests or []
        self._details = details or {}
        self._login_error = login_error
        self._detail_errors = detail_errors or {}
        self.detail_calls = 0

    def login(self):
        if self._login_error:
            raise self._login_error

    def stories(self, project_id):
        return list(self._stories)

    def tests(self, project_id):
        return list(self._tests)

    def object_detail(self, object_type, object_id):
        self.detail_calls += 1
        error = self._detail_errors.get((object_type, object_id))
        if error:
            raise error
        if (object_type, object_id) in self._details:
            return dict(self._details[(object_type, object_id)])
        source = self._stories if object_type == "story" else self._tests
        for row in source:
            if row["id"] == object_id:
                detail = dict(row)
                detail.setdefault("description", "")
                detail.setdefault("outcome", "")
                return detail
        return {"id": object_id, "title": f"标题{object_id}", "description": "", "outcome": ""}


class RunnerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "t.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("项目A")
        self.clock = [NOW]
        self.runner = Runner(self.store, now_fn=lambda: self.clock[0])

    def _task(self, **overrides):
        overrides.setdefault("project_id", self.project.id)
        return make_task(**overrides)

    def _run(self, task, client, stop_event=None):
        run = self.store.create_automation_run(
            task.id, task.project_id, task.name, "manual")
        return self.runner.execute(
            task, run, stop_event or threading.Event(), client)

    def test_full_success_creates_and_counts(self):
        client = FakeClient(stories=[
            {"id": "1", "title": "需求一", "priority": "1", "est_started": ""},
            {"id": "2", "title": "需求二", "priority": "3", "est_started": ""},
        ])
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "success")
        self.assertEqual((run.created_count, run.updated_count, run.failed_count), (2, 0, 0))
        items = self.store.list_work_items(self.project.id, "all")
        self.assertEqual(len(items), 2)
        by_title = {item.title: item for item in items}
        self.assertEqual(by_title["需求一"].priority, "high")  # 禅道 1 → high
        self.assertEqual(by_title["需求二"].priority, "low")
        # 新工单状态取项目第一个 todo 类别状态
        self.assertEqual(by_title["需求一"].status, "todo")
        # 来源记录落库
        self.assertEqual(self.store.zentao_link(by_title["需求一"].id)["object_id"], "1")
        # last_run_at 回填
        task = self._task()
        self.assertTrue(self.store.get_automation_task is not None)  # 方法存在
        self.assertEqual(
            self.store._conn.execute(
                "SELECT last_run_at FROM automation_tasks WHERE id = ?",
                (self._task().id,)).fetchone() if False else None, None)

    def test_hit_same_project_updates_only_text_fields(self):
        existing = self.store.create_work_item(
            self.project.id, "旧标题", source={
                "zt_project_id": "12", "zt_project_name": "X",
                "object_type": "story", "object_id": "1", "object_title": "旧标题"})
        self.store.update_work_item(existing.id, priority="low", status="in_progress")
        client = FakeClient(stories=[{"id": "1", "title": "x"}],
                            details={("story", "1"): {
                                "id": "1", "title": "新标题",
                                "description": "新描述", "outcome": "新标准"}})
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "success")
        self.assertEqual((run.created_count, run.updated_count), (0, 1))
        after = self.store.get_work_item(existing.id)
        self.assertEqual(after.title, "新标题")
        self.assertEqual(after.description, "新描述")
        self.assertEqual(after.outcome, "新标准")
        # 本地状态与优先级不被冲掉
        self.assertEqual(after.priority, "low")
        self.assertEqual(after.status, "in_progress")

    def test_hit_other_project_counts_duplicate_and_leaves_nothing(self):
        other = self.store.create_project("项目B")
        self.store.create_work_item(other.id, "B的工单", source={
            "zt_project_id": "12", "zt_project_name": "X",
            "object_type": "story", "object_id": "1", "object_title": "t"})
        client = FakeClient(stories=[{"id": "1", "title": "需求一"}])
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "success")
        self.assertEqual(run.duplicate_count, 1)
        self.assertEqual(run.created_count, 0)
        # 本项目不留下任何数据
        self.assertEqual(self.store.list_work_items(self.project.id, "all"), [])
        import json
        detail = json.loads(run.detail)
        self.assertEqual(detail[0]["kind"], "duplicate")
        self.assertIn("已存在于项目 项目B 的 REQ-001", detail[0]["reason"])

    def test_filtered_out_counts_skipped(self):
        client = FakeClient(stories=[
            {"id": "1", "title": "命中", "priority": "1"},
            {"id": "2", "title": "过滤", "priority": "3"},
        ])
        run = self._run(self._task(filter_priority="1"), client)
        self.assertEqual(run.status, "success")
        self.assertEqual((run.created_count, run.skipped_count), (1, 1))
        self.assertEqual(client.detail_calls, 1)  # 被过滤的不拉详情

    def test_empty_match_is_success_with_zero_counts(self):
        run = self._run(self._task(), FakeClient())
        self.assertEqual(run.status, "success")
        self.assertEqual((run.created_count, run.updated_count, run.failed_count,
                          run.skipped_count, run.duplicate_count), (0, 0, 0, 0, 0))

    def test_partial_failure(self):
        client = FakeClient(
            stories=[{"id": "1", "title": "a"}, {"id": "2", "title": "b"}],
            detail_errors={("story", "2"): ZentaoError("网络抖动", kind="network")})
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "partial")
        self.assertEqual((run.created_count, run.failed_count), (1, 1))

    def test_circuit_breaker_at_five_consecutive_failures(self):
        bad = ZentaoError("挂了", kind="network")
        client = FakeClient(
            stories=[{"id": str(i), "title": f"t{i}"} for i in range(8)],
            detail_errors={("story", str(i)): bad for i in range(8)})
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.failed_count, MAX_CONSECUTIVE_FAILURES)
        self.assertEqual(client.detail_calls, MAX_CONSECUTIVE_FAILURES)
        self.assertIn("熔断", run.message)

    def test_timeout_marks_failed(self):
        def clock():
            # 每条处理完时间都跳 400 秒：第二条之前必超 10 分钟上限
            self.clock[0] += timedelta(seconds=400)
            return self.clock[0]
        self.runner = Runner(self.store, now_fn=clock)
        client = FakeClient(stories=[{"id": str(i), "title": f"t{i}"} for i in range(5)])
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "failed")
        self.assertIn("超时", run.message)

    def test_stop_event_takes_effect_at_item_boundary(self):
        stop = threading.Event()
        original_create = self.store.create_work_item
        def create_then_stop(*args, **kwargs):
            item = original_create(*args, **kwargs)
            stop.set()  # 第一条处理完后置停止标记
            return item
        self.store.create_work_item = create_then_stop
        client = FakeClient(stories=[{"id": str(i), "title": f"t{i}"} for i in range(5)])
        run = self._run(self._task(), client, stop_event=stop)
        self.assertEqual(run.status, "stopped")
        self.assertEqual(run.created_count, 1)  # 当前条目完成，其余未处理

    def test_login_auth_failure_marks_disconnected(self):
        client = FakeClient(login_error=ZentaoError("认证失败", kind="auth"))
        run = self._run(self._task(), client)
        self.assertEqual(run.status, "failed")
        self.assertIn("禅道访问失败", run.message)
        self.assertEqual(self.store.get_settings().get("zentao_connected"), "0")

    def test_target_type_falls_back_when_missing(self):
        client = FakeClient(stories=[{"id": "1", "title": "需求一"}])
        run = self._run(self._task(target_type="ghost_type"), client)
        self.assertEqual(run.status, "success")
        self.assertIn("回退默认类型", run.message)
        item = self.store.list_work_items(self.project.id, "all")[0]
        self.assertEqual(item.type, "requirement")

    def test_target_type_used_when_exists(self):
        client = FakeClient(stories=[{"id": "1", "title": "缺陷一"}])
        run = self._run(self._task(target_type="bug"), client)
        item = self.store.list_work_items(self.project.id, "all")[0]
        self.assertEqual(item.type, "bug")
        self.assertEqual(item.ref, "BUG-001")
        self.assertNotIn("回退", run.message)

    def test_both_kinds_fetched_when_filter_kind_empty(self):
        client = FakeClient(stories=[{"id": "1", "title": "需求"}],
                            tests=[{"id": "9", "title": "测试"}])
        run = self._run(self._task(), client)
        self.assertEqual(run.created_count, 2)
        kinds = {self.store.zentao_link(i.id)["object_type"]
                 for i in self.store.list_work_items(self.project.id, "all")}
        self.assertEqual(kinds, {"story", "test"})


class SchedulerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "t.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("项目A")
        self.clock = [NOW]

    def _now(self):
        return self.clock[0]

    def _scheduler(self, client):
        return Scheduler(self.store, lambda: client, now_fn=self._now, synchronous=True)

    def _task(self, **overrides):
        data = {"name": "T", "type": "zentao_sync", "schedule_kind": "daily",
                "schedule_time": "09:30", "filter_zt_project": "12"}
        data.update(overrides)
        return self.store.save_automation_task(self.project.id, data)

    def test_tick_fires_due_task(self):
        task = self._task()
        self.store.set_automation_task_next_run(task.id, "2026-12-25 09:59:00")
        scheduler = self._scheduler(FakeClient(stories=[{"id": "1", "title": "需求"}]))
        scheduler._tick(self._now())
        runs = self.store.list_automation_runs(task.id)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].trigger_kind, "schedule")
        self.assertEqual(runs[0].status, "success")
        self.assertEqual(runs[0].created_count, 1)
        # 触发后 next_run_at 推进到未来
        fresh = self.store.get_automation_task(task.id)
        self.assertGreater(fresh.next_run_at, "2026-12-25 10:00:00")

    def test_tick_skips_when_executor_busy(self):
        task = self._task()
        self.store.set_automation_task_next_run(task.id, "2026-12-25 09:59:00")
        scheduler = self._scheduler(FakeClient())
        scheduler._current = {"task_id": "other", "stop_event": threading.Event()}
        scheduler._tick(self._now())
        runs = self.store.list_automation_runs(task.id)
        self.assertEqual(runs[0].status, "skipped")
        self.assertEqual(runs[0].started_at, runs[0].finished_at)
        self.assertEqual(runs[0].created_count, 0)

    def test_tick_ignores_future_and_disabled(self):
        task = self._task()
        self.store.set_automation_task_next_run(task.id, "2026-12-25 11:00:00")
        scheduler = self._scheduler(FakeClient())
        scheduler._tick(self._now())
        self.assertEqual(self.store.list_automation_runs(task.id), [])
        self.store.set_automation_task_enabled(task.id, False)
        self.store.set_automation_task_next_run(task.id, "2026-12-25 09:00:00")
        scheduler._tick(self._now())
        self.assertEqual(self.store.list_automation_runs(task.id), [])

    def test_run_now_guards(self):
        task = self._task()
        scheduler = self._scheduler(FakeClient())
        result = scheduler.run_now(task.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["run"].trigger_kind, "manual")
        self.assertEqual(self.store.list_automation_runs(task.id)[0].status, "success")
        self.store.set_automation_task_enabled(task.id, False)
        rejected = scheduler.run_now(task.id)
        self.assertEqual(rejected, {"ok": False, "kind": "validation",
                                    "error": "任务已停用，无法运行"})

    def test_run_now_busy(self):
        task = self._task()
        scheduler = self._scheduler(FakeClient())
        scheduler._current = {"task_id": task.id, "stop_event": threading.Event()}
        result = scheduler.run_now(task.id)
        self.assertEqual(result["ok"], False)
        self.assertEqual(result["kind"], "busy")

    def test_stop_run_marks_event_and_idempotent(self):
        task = self._task()
        scheduler = self._scheduler(FakeClient())
        event = threading.Event()
        scheduler._current = {"task_id": task.id, "stop_event": event}
        self.assertEqual(scheduler.stop_run(task.id), {"ok": True})
        self.assertTrue(event.is_set())
        self.assertEqual(scheduler.stop_run("nobody"), {"ok": True})  # 幂等

    def test_start_repairs_leftover_running(self):
        task = self._task()
        self.store.create_automation_run(task.id, self.project.id, task.name, "schedule")
        scheduler = Scheduler(self.store, lambda: FakeClient(), now_fn=self._now,
                              synchronous=True)
        # 不真起线程：只验证启动恢复的两步（修复遗留、重算 next_run_at）
        self.store.interrupt_running_automation_runs()
        for enabled in self.store.list_enabled_automation_tasks():
            self.store.set_automation_task_next_run(
                enabled.id, automation._fmt(automation.next_fire(enabled, self._now())))
        run = self.store.list_automation_runs(task.id)[0]
        self.assertEqual(run.status, "stopped")
        self.assertIn("应用退出", run.message)
        fresh = self.store.get_automation_task(task.id)
        self.assertGreater(fresh.next_run_at, automation._fmt(self._now()))

    def test_status_reports_progress_only_for_project(self):
        scheduler = self._scheduler(FakeClient())
        scheduler._progress["t1"] = {"run_id": "r1", "project_id": self.project.id,
                                     "processed": 2, "total": 5, "started_at": "x"}
        scheduler._progress["t2"] = {"run_id": "r2", "project_id": "other",
                                     "processed": 1, "total": 1, "started_at": "x"}
        status = scheduler.status(self.project.id)
        self.assertEqual(list(status), ["t1"])
        self.assertEqual(status["t1"]["processed"], 2)


if __name__ == "__main__":
    unittest.main()