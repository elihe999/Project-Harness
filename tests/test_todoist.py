#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Todoist 接入的单元测试：字段映射、错误分类、推送的四种走向（新建/更新/关闭/重建）。"""
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from project_harness import todoist
from project_harness.bridge import Api
from project_harness.storage import Store


def http_error(status, body=b'{"error": "nope"}'):
    return urllib.error.HTTPError(
        "https://api.todoist.com/rest/v2/tasks", status, "err", {}, io.BytesIO(body)
    )


class FakeResponse:
    def __init__(self, payload):
        self._body = b"" if payload is None else json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PayloadTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统", path=self.tmp.name)
        self.item = self.store.create_work_item(
            self.project.id, "用户登录", description="邮箱密码登录",
            outcome="能进首页\n密码错给提示", priority="high", end_at="2026-12-31",
        )

    def test_payload_maps_ref_priority_and_due(self):
        payload = todoist.task_payload(self.project, self.item)
        self.assertEqual(payload["content"], "REQ-001 用户登录")
        self.assertEqual(payload["priority"], 4)          # high → 4（最紧急）
        self.assertEqual(payload["due_date"], "2026-12-31")
        self.assertIn("博客系统 · 需求", payload["description"])
        self.assertIn("邮箱密码登录", payload["description"])
        self.assertIn("## 验收标准", payload["description"])
        self.assertIn("- 能进首页", payload["description"])

    def test_payload_skips_empty_sections(self):
        plain = self.store.create_work_item(self.project.id, "只有标题", priority="low")
        payload = todoist.task_payload(self.project, plain)
        self.assertNotIn("due_date", payload)
        self.assertEqual(payload["priority"], 1)
        self.assertNotIn("##", payload["description"])
        self.assertEqual(payload["description"], "博客系统 · 需求")

    def test_rows_accepts_list_and_paginated(self):
        self.assertEqual(todoist._rows([{"id": 1}]), [{"id": 1}])
        self.assertEqual(todoist._rows({"results": [{"id": 2}]}), [{"id": 2}])
        self.assertEqual(todoist._rows(None), [])


class RequestTestCase(unittest.TestCase):
    def test_401_is_reported_as_token_problem(self):
        with mock.patch("urllib.request.urlopen", side_effect=http_error(401)):
            with self.assertRaises(todoist.TodoistError) as ctx:
                todoist.projects("bad")
        self.assertEqual(ctx.exception.kind, "token")
        self.assertIn("token", str(ctx.exception))

    def test_429_is_reported_as_limit(self):
        with mock.patch("urllib.request.urlopen", side_effect=http_error(429)):
            with self.assertRaises(todoist.TodoistError) as ctx:
                todoist.projects("x")
        self.assertEqual(ctx.exception.kind, "limit")

    def test_network_failure_is_reported_as_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("boom")):
            with self.assertRaises(todoist.TodoistError) as ctx:
                todoist.projects("x")
        self.assertEqual(ctx.exception.kind, "network")

    def test_projects_normalises_ids(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(
            [{"id": 123, "name": "收件箱"}, {"id": "9", "name": "工作"}]
        )):
            rows = todoist.projects("ok")
        self.assertEqual(rows, [{"id": "123", "name": "收件箱"}, {"id": "9", "name": "工作"}])

    def test_close_and_reopen_hit_the_right_paths(self):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append((req.get_method(), req.full_url))
            return FakeResponse(None)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            todoist.close_task("t", "42")
            todoist.reopen_task("t", "42")
            todoist.update_task("t", "42", {"content": "x"})
        self.assertEqual(seen, [
            ("POST", "https://api.todoist.com/rest/v2/tasks/42/close"),
            ("POST", "https://api.todoist.com/rest/v2/tasks/42/reopen"),
            ("POST", "https://api.todoist.com/rest/v2/tasks/42"),
        ])


class PushTestCase(unittest.TestCase):
    """推送的四条路：新建、更新、关闭、Todoist 里被删了要重建。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="window")
        self.project = self.store.create_project("博客系统", path=self.tmp.name)
        self.item = self.store.create_work_item(self.project.id, "用户登录", priority="high")

        self.calls = []
        self.fail_update = None
        patches = {
            "create_task": self._create,
            "update_task": self._update,
            "close_task": self._simple("close"),
            "reopen_task": self._simple("reopen"),
            "projects": lambda token, timeout=20: [{"id": "7", "name": "工作"}],
        }
        for name, fake in patches.items():
            patcher = mock.patch.object(todoist, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.seq = 0

    def _create(self, token, payload, timeout=20):
        self.seq += 1
        self.calls.append(("create", payload))
        return {"id": f"t{self.seq}"}

    def _update(self, token, task_id, payload, timeout=20):
        self.calls.append(("update", task_id, payload))
        if self.fail_update:
            raise self.fail_update

    def _simple(self, name):
        def fake(token, task_id, timeout=20):
            self.calls.append((name, task_id))
        return fake

    def test_without_token_nothing_happens(self):
        result = self.api.push_to_todoist(self.project.id)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "todoist_token")
        self.assertEqual(self.calls, [])
        self.assertFalse(self.api.todoist_status()["has_token"])

    def test_first_push_creates_then_updates_the_same_task(self):
        self.store.set_setting("todoist_token", "ok")
        first = self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertTrue(first["ok"])
        self.assertEqual(first["pushed"][0]["action"], "created")
        self.assertEqual(first["pushed"][0]["task_id"], "t1")
        self.assertEqual(first["links"][self.item.id]["task_id"], "t1")

        second = self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertEqual(second["pushed"][0]["action"], "updated")
        self.assertEqual([call[0] for call in self.calls], ["create", "update"])
        self.assertEqual(self.calls[1][1], "t1")
        self.assertEqual(self.store.todoist_links(), self.api.todoist_status()["links"])

    def test_push_puts_tasks_into_the_chosen_project(self):
        self.store.set_setting("todoist_token", "ok")
        self.store.set_setting("todoist_project", "7")
        self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertEqual(self.calls[0][1]["project_id"], "7")

    def test_done_item_gets_closed_and_reopened(self):
        self.store.set_setting("todoist_token", "ok")
        self.api.push_to_todoist(self.project.id, self.item.id)
        self.store.update_work_item(self.item.id, status="done")

        closed = self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertEqual(closed["pushed"][0]["action"], "closed")
        self.assertIn(("close", "t1"), self.calls)
        # 再推一次不重复关闭
        before = len(self.calls)
        self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertEqual(len(self.calls), before)

        self.store.update_work_item(self.item.id, status="in_progress")
        self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertIn(("reopen", "t1"), self.calls)

    def test_task_deleted_in_todoist_is_recreated(self):
        self.store.set_setting("todoist_token", "ok")
        self.api.push_to_todoist(self.project.id, self.item.id)
        self.fail_update = todoist.TodoistError("没了", kind="api", status=404)

        result = self.api.push_to_todoist(self.project.id, self.item.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["pushed"][0]["action"], "created")
        self.assertEqual(result["pushed"][0]["task_id"], "t2")
        self.assertEqual(self.store.todoist_link(self.item.id)["task_id"], "t2")

    def test_failure_is_reported_per_item_and_the_rest_still_push(self):
        self.store.set_setting("todoist_token", "ok")
        other = self.store.create_work_item(self.project.id, "注册")

        def flaky(token, payload, timeout=20):
            if payload["content"].endswith("用户登录"):
                raise todoist.TodoistError("限流了", kind="limit", status=429)
            return {"id": "ok1"}

        with mock.patch.object(todoist, "create_task", flaky):
            result = self.api.push_to_todoist(self.project.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["summary"]["failed"], 1)
        self.assertEqual(result["summary"]["pushed"], 1)
        self.assertEqual(result["failed"][0]["kind"], "limit")
        self.assertEqual(result["pushed"][0]["ref"], other.ref)

    def test_projects_endpoint_reports_bad_token(self):
        self.store.set_setting("todoist_token", "ok")
        with mock.patch.object(todoist, "projects",
                               side_effect=todoist.TodoistError("不认", kind="token", status=401)):
            result = self.api.todoist_projects()
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "todoist_token")
        self.assertIn("不认", result["error"])

    def test_projects_endpoint_lists_projects(self):
        self.store.set_setting("todoist_token", "ok")
        result = self.api.todoist_projects()
        self.assertEqual(result["projects"], [{"id": "7", "name": "工作"}])


if __name__ == "__main__":
    unittest.main()
