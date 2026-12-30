#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据层的单元测试：表结构、校验、编号、级联删除、旧库迁移。"""
import base64
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from project_harness.models import DEFAULT_STATUS_LABELS
from project_harness.canvas import CanvasCycleError, CanvasError, CanvasLimitError
from project_harness.storage import (
    DuplicateNameError,
    NotFoundError,
    Store,
    ValidationError,
)


def table_names(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def scalar(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def execute(db_path, statement, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


LEGACY_SCHEMA = """
CREATE TABLE projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active',
    path        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE requirements (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL DEFAULT 'requirement',
    number      INTEGER NOT NULL,
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    acceptance  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'todo',
    priority    TEXT NOT NULL DEFAULT 'medium',
    start_at    TEXT NOT NULL DEFAULT '',
    end_at      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, kind, number)
);
CREATE TABLE settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
"""


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db_path = self.tmp / "test.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)


class StoreSchemaTestCase(StoreTestCase):
    def test_tables(self):
        names = table_names(self.db_path)
        self.assertTrue({"projects", "item_types", "work_items", "settings"} <= names)
        # 需求和缺陷共用一张表，不再有各自的表
        self.assertNotIn("requirements", names)

    def test_work_items_table_keeps_the_columns_we_query(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(work_items)")}
            ddl = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'work_items'"
            ).fetchone()[0]
        finally:
            conn.close()
        expected = {
            "id", "project_id", "type", "number", "title", "description", "outcome",
            "status", "priority", "start_at", "end_at", "created_at", "updated_at",
            "iteration_id", "parent_id", "deleted_at", "prompt_template_id",
        }
        self.assertEqual(columns, expected)
        self.assertIn("UNIQUE (project_id, type, number)", ddl)  # 编号只在同一个类型里不重复
        self.assertIn("ON DELETE CASCADE", ddl)

    def test_builtin_types_are_seeded(self):
        types = self.store.list_item_types()
        self.assertEqual([t.key for t in types], ["requirement", "bug"])
        self.assertEqual([t.name for t in types], ["需求", "缺陷"])
        self.assertEqual([t.prefix for t in types], ["REQ", "BUG"])
        self.assertEqual([t.builtin for t in types], [True, True])
        self.assertEqual([t.position for t in types], [0, 1])

    def test_builtin_types_have_their_wording(self):
        requirement, bug = self.store.list_item_types()
        self.assertEqual((requirement.detail, requirement.extra), ("需求描述", "验收标准"))
        self.assertEqual((bug.detail, bug.extra), ("缺陷描述", "期望结果"))

    def test_builtin_types_are_not_reset_when_reopened(self):
        self.store.update_item_type("bug", name="Bug", prefix="FIX")
        self.store.close()
        with Store(self.db_path) as store:
            self.assertEqual(store.list_item_types()[1].name, "Bug")
            self.assertEqual(store.list_item_types()[1].prefix, "FIX")

    def test_foreign_key_enforcement_is_on(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO work_items (id, project_id, type, number, title, created_at, "
                    "updated_at) VALUES ('x', 'nope', 'requirement', 1, 't', '', '')"
                )
        finally:
            conn.close()


class ProjectTestCase(StoreTestCase):
    def test_create_and_get(self):
        project = self.store.create_project("  博客系统  ", description="  个人博客  ")
        self.assertEqual((project.name, project.description), ("博客系统", "个人博客"))
        self.assertEqual(project.status, "active")
        self.assertEqual(project.created_at, project.updated_at)
        self.assertRegex(project.updated_at, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertEqual(self.store.get_project(project.id).name, "博客系统")

    def test_create_rejects_duplicates_and_blank_names(self):
        self.store.create_project("博客系统")
        with self.assertRaises(DuplicateNameError):
            self.store.create_project(" 博客系统 ")
        with self.assertRaises(ValidationError):
            self.store.create_project("   ")
        with self.assertRaises(ValidationError):
            self.store.create_project("x", status="unknown")

    def test_get_missing_project(self):
        with self.assertRaises(NotFoundError):
            self.store.get_project("missing")

    def test_update(self):
        project = self.store.create_project("博客系统", description="第一版")
        updated = self.store.update_project(project.id, name="  新名字  ", status="paused")
        self.assertEqual((updated.name, updated.status), ("新名字", "paused"))
        self.assertEqual(updated.description, "第一版")  # 没提交的字段不变

    def test_update_keeps_timestamp_until_something_changes(self):
        project = self.store.create_project("博客系统", description="第一版")
        with mock.patch("project_harness.storage._now", return_value="2030-01-01 00:00:00"):
            same = self.store.update_project(project.id, name="博客系统")
            self.assertEqual(same.updated_at, project.updated_at)
            changed = self.store.update_project(project.id, description="第二版")
            self.assertEqual(changed.updated_at, "2030-01-01 00:00:00")

    def test_update_rejects_unknown_fields_and_bad_values(self):
        project = self.store.create_project("博客系统")
        with self.assertRaises(ValueError):  # 传错字段名是程序 bug，不是用户输入问题
            self.store.update_project(project.id, colour="red")
        with self.assertRaises(ValidationError):
            self.store.update_project(project.id, name="  ")
        with self.assertRaises(ValidationError):
            self.store.update_project(project.id, status="done")
        with self.assertRaises(NotFoundError):
            self.store.update_project("missing", name="x")

    def test_multiple_paths(self):
        project = self.store.create_project("多目录", paths=["D:/a", "D:/b", "d:/A"])
        self.assertEqual(project.paths, ["D:/a", "D:/b"])
        self.assertEqual(project.path, "D:/a")
        updated = self.store.update_project(project.id, paths=["D:/b", "D:/a"])
        self.assertEqual(updated.paths, ["D:/b", "D:/a"])
        self.assertEqual(updated.path, "D:/b")
        # 只传单个 path（旧调用）会把列表收敛成这一条
        single = self.store.update_project(project.id, path="E:/only")
        self.assertEqual(single.paths, ["E:/only"])
        self.assertEqual(single.path, "E:/only")
        cleared = self.store.update_project(project.id, paths=[])
        self.assertEqual(cleared.paths, [])
        self.assertEqual(cleared.path, "")

    def test_prompt_path_must_belong_to_project(self):
        project = self.store.create_project("多目录", paths=["D:/a", "D:/b"])
        self.assertEqual(self.store.set_project_prompt_path(project.id, "D:/b"), "D:/b")
        self.assertEqual(self.store.get_project(project.id).prompt_path, "D:/b")
        with self.assertRaises(ValidationError):
            self.store.set_project_prompt_path(project.id, "D:/nope")

    def test_delete_cascades_to_work_items(self):
        project = self.store.create_project("博客系统")
        self.store.create_work_item(project.id, "用户登录")
        self.store.create_work_item(project.id, "登录后白屏", type="bug")
        self.store.delete_project(project.id)
        self.assertEqual(scalar(self.db_path, "SELECT COUNT(*) FROM work_items"), 0)
        with self.assertRaises(NotFoundError):
            self.store.delete_project(project.id)

    def test_list_projects_includes_every_type_in_the_stats(self):
        blog = self.store.create_project("博客系统")
        self.store.create_project("工具站")
        self.store.create_work_item(blog.id, "用户登录", status="done")
        self.store.create_work_item(blog.id, "登录后白屏", type="bug", status="cancelled")
        self.store.create_work_item(blog.id, "第三条")

        projects = self.store.list_projects()
        self.assertEqual([p.name for p in projects], ["博客系统", "工具站"])
        self.assertEqual((projects[0].total, projects[0].done, projects[0].cancelled), (3, 1, 1))
        self.assertEqual((projects[1].total, projects[1].done), (0, 0))

    def test_list_projects_can_hide_archived(self):
        self.store.create_project("博客系统")
        archived = self.store.create_project("旧项目", status="archived")
        self.assertEqual(len(self.store.list_projects()), 2)
        self.assertEqual(
            [p.name for p in self.store.list_projects(include_archived=False)], ["博客系统"]
        )
        self.assertEqual(self.store.get_project(archived.id).status, "archived")
        self.assertTrue(archived.archived_at)
        restored = self.store.update_project(archived.id, status="active")
        self.assertEqual(restored.status, "active")
        self.assertEqual(restored.archived_at, "")


class ItemTypeTestCase(StoreTestCase):
    def test_create_with_explicit_prefix(self):
        item_type = self.store.create_item_type(
            "  技术支持  ", prefix=" sup ", detail_title="问题描述", extra_title="处理结果",
        )
        self.assertEqual((item_type.name, item_type.prefix), ("技术支持", "SUP"))
        self.assertEqual((item_type.detail, item_type.extra), ("问题描述", "处理结果"))
        self.assertFalse(item_type.builtin)
        self.assertTrue(item_type.key.startswith("c"))
        self.assertEqual(item_type.position, 2)  # 排在两个内置类型后面

    def test_titles_fall_back_to_the_type_name(self):
        item_type = self.store.create_item_type("技术支持")
        self.assertEqual((item_type.detail, item_type.extra), ("技术支持描述", "技术支持结果"))

    def test_prefix_is_picked_when_left_blank(self):
        english = self.store.create_item_type("Support")
        self.assertEqual(english.prefix, "SUPP")  # 英文名取前四个字母
        chinese = self.store.create_item_type("技术支持")
        self.assertEqual(chinese.prefix, "T1")  # 中文名用 T1、T2……
        second = self.store.create_item_type("售后支持")
        self.assertEqual(second.prefix, "T2")

    def test_create_rejects_bad_input(self):
        with self.assertRaises(ValidationError) as caught:
            self.store.create_item_type("  ")
        self.assertEqual(caught.exception.field, "name")

        with self.assertRaises(DuplicateNameError):
            self.store.create_item_type("需求")
        with self.assertRaises(ValidationError) as caught:
            self.store.create_item_type("运维", prefix="运维")
        self.assertEqual(caught.exception.field, "prefix")
        with self.assertRaises(ValidationError) as caught:
            self.store.create_item_type("运维", prefix="ABCDEFG")
        self.assertEqual(caught.exception.field, "prefix")
        with self.assertRaises(ValidationError) as caught:
            self.store.create_item_type("运维", prefix="req")
        self.assertEqual(caught.exception.field, "prefix")
        self.assertIn("已经被别的类型用了", str(caught.exception))

        with self.assertRaises(ValidationError):
            self.store.create_item_type("很长很长很长很长很长很长很长很长很长很长很长的名字")

    def test_update(self):
        item_type = self.store.create_item_type("技术支持", prefix="SUP")
        updated = self.store.update_item_type(
            item_type.key, name="  售后支持  ", extra_title="处理结果"
        )
        self.assertEqual((updated.name, updated.extra), ("售后支持", "处理结果"))
        self.assertEqual(updated.prefix, "SUP")  # 没提交的字段不变

    def test_update_can_change_titles_of_builtin_types(self):
        updated = self.store.update_item_type("bug", extra_title="解决标准")
        self.assertEqual(updated.extra, "解决标准")
        self.assertEqual(updated.name, "缺陷")
        self.assertTrue(updated.builtin)

    def test_update_rejects_blank_or_taken_prefix(self):
        support = self.store.create_item_type("技术支持", prefix="SUP")
        with self.assertRaises(ValidationError) as caught:
            self.store.update_item_type(support.key, prefix="")
        self.assertEqual(caught.exception.field, "prefix")
        with self.assertRaises(ValidationError):
            self.store.update_item_type(support.key, prefix="BUG")
        # 改成自己已经在用的前缀不算冲突
        self.assertEqual(self.store.update_item_type(support.key, prefix="sup").prefix, "SUP")

    def test_update_rejects_unknown_fields(self):
        support = self.store.create_item_type("技术支持")
        # key / builtin / position 由程序维护，不能从界面改
        with self.assertRaises(ValueError):
            self.store.update_item_type(support.key, builtin=1)
        with self.assertRaises(NotFoundError):
            self.store.update_item_type("missing", name="x")

    def test_builtin_types_cannot_be_deleted(self):
        with self.assertRaises(ValidationError) as caught:
            self.store.delete_item_type("requirement")
        self.assertIn("内置类型", str(caught.exception))
        self.assertEqual(len(self.store.list_item_types()), 2)

    def test_a_type_with_work_items_cannot_be_deleted(self):
        support = self.store.create_item_type("技术支持", prefix="SUP")
        project = self.store.create_project("博客系统")
        self.store.create_work_item(project.id, "导出失败", type=support.key)
        with self.assertRaises(ValidationError) as caught:
            self.store.delete_item_type(support.key)
        self.assertIn("还有 1 条工单", str(caught.exception))
        self.assertEqual(self.store.get_item_type(support.key).name, "技术支持")

    def test_delete(self):
        support = self.store.create_item_type("技术支持", prefix="SUP")
        self.store.delete_item_type(support.key)
        self.assertEqual([t.key for t in self.store.list_item_types()], ["requirement", "bug"])
        with self.assertRaises(NotFoundError):
            self.store.delete_item_type(support.key)


class WorkItemTestCase(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.project = self.store.create_project("博客系统")
        self.support = self.store.create_item_type("技术支持", prefix="SUP")

    def test_create_and_get(self):
        item = self.store.create_work_item(
            self.project.id, "  用户登录  ", description="  邮箱登录  ", outcome="  能进入首页  ",
            priority="high", start_at=" 2026-12-20 ", end_at="2026-12-31",
        )
        self.assertEqual((item.title, item.description), ("用户登录", "邮箱登录"))
        self.assertEqual((item.outcome, item.start_at), ("能进入首页", "2026-12-20"))
        self.assertEqual(item.ref, "REQ-001")
        self.assertEqual((item.type, item.type_name), ("requirement", "需求"))
        self.assertEqual(item.status_label, "待开始")
        self.assertEqual(item.priority_label, "高")
        self.assertEqual(item.detail_titles, ("需求描述", "验收标准"))
        self.assertEqual(self.store.get_work_item(item.id).title, "用户登录")

    def test_numbers_are_per_project_and_per_type(self):
        first = self.store.create_work_item(self.project.id, "用户登录")
        second = self.store.create_work_item(self.project.id, "文章分页")
        bug = self.store.create_work_item(self.project.id, "登录后白屏", type="bug")
        ticket = self.store.create_work_item(self.project.id, "导出失败", type=self.support.key)

        self.assertEqual([first.ref, second.ref], ["REQ-001", "REQ-002"])
        self.assertEqual(bug.ref, "BUG-001")
        self.assertEqual(ticket.ref, "SUP-001")

        # 另一个项目从 001 重新开始
        other = self.store.create_project("工具站")
        self.assertEqual(self.store.create_work_item(other.id, "批量导入").ref, "REQ-001")

    def test_bug_uses_the_bug_wording(self):
        bug = self.store.create_work_item(self.project.id, "登录后白屏", type="bug", status="in_progress")
        self.assertEqual(bug.type_name, "缺陷")
        self.assertEqual(bug.status_label, "进行中")
        self.assertEqual(bug.detail_titles, ("缺陷描述", "期望结果"))

    def test_custom_type_uses_its_own_wording(self):
        ticket = self.store.create_work_item(
            self.project.id, "导出失败", type=self.support.key, status="in_progress"
        )
        self.assertEqual(ticket.type_name, "技术支持")
        self.assertEqual(ticket.ref, "SUP-001")
        # 状态文案统一取自项目状态配置（默认四个内置状态）
        self.assertEqual(ticket.status_label, DEFAULT_STATUS_LABELS["in_progress"])

    def test_blank_type_falls_back_to_the_default(self):
        item = self.store.create_work_item(self.project.id, "用户登录", type="")
        self.assertEqual(item.type, "requirement")

    def test_create_rejects_bad_input(self):
        with self.assertRaises(ValidationError) as caught:
            self.store.create_work_item(self.project.id, "   ")
        self.assertEqual(caught.exception.field, "title")

        with self.assertRaises(ValidationError) as caught:
            self.store.create_work_item(self.project.id, "x" * 201)
        self.assertEqual(caught.exception.field, "title")

        with self.assertRaises(ValidationError) as caught:
            self.store.create_work_item(self.project.id, "用户登录", type="nope")
        self.assertEqual(caught.exception.field, "type")
        self.assertIn("未知的工单类型", str(caught.exception))

        with self.assertRaises(ValidationError):
            self.store.create_work_item(self.project.id, "用户登录", status="later")
        with self.assertRaises(ValidationError):
            self.store.create_work_item(self.project.id, "用户登录", priority="urgent")

        with self.assertRaises(NotFoundError):
            self.store.create_work_item("missing", "用户登录")

        # 出错时不会留下半条数据
        self.assertEqual(self.store.list_work_items(self.project.id), [])

    def test_dates_are_validated(self):
        for bad in ("2026-1-5", "20261220", "2026/12/20", "2026-02-30", "明天"):
            with self.assertRaises(ValidationError) as caught:
                self.store.create_work_item(self.project.id, "排期", start_at=bad)
            self.assertEqual(caught.exception.field, "start_at", bad)

        with self.assertRaises(ValidationError) as caught:
            self.store.create_work_item(
                self.project.id, "排期", start_at="2026-12-20", end_at="2026-12-01"
            )
        self.assertEqual(caught.exception.field, "end_at")
        self.assertIn("不能早于", str(caught.exception))

        # 只填一个、或者两个都不填都没问题
        self.store.create_work_item(self.project.id, "只有开始", start_at="2026-12-20")
        self.store.create_work_item(self.project.id, "只有结束", end_at="2026-12-20")
        self.assertEqual(len(self.store.list_work_items(self.project.id)), 2)

    def test_list_orders_by_status_then_priority_then_number(self):
        todo = self.store.create_work_item(self.project.id, "待开始", priority="low")
        doing = self.store.create_work_item(
            self.project.id, "进行中", status="in_progress", priority="low"
        )
        urgent = self.store.create_work_item(self.project.id, "高优先级待开始", priority="high")
        done = self.store.create_work_item(self.project.id, "已完成", status="done")
        cancelled = self.store.create_work_item(self.project.id, "已取消", status="cancelled")

        items = self.store.list_work_items(self.project.id)
        self.assertEqual(
            [item.id for item in items], [doing.id, urgent.id, todo.id, done.id, cancelled.id]
        )

    def test_list_filters(self):
        self.store.create_work_item(self.project.id, "用户登录", priority="high")
        self.store.create_work_item(self.project.id, "文章分页", status="in_progress")
        bug = self.store.create_work_item(self.project.id, "登录后白屏", type="bug")
        ticket = self.store.create_work_item(self.project.id, "导出失败", type=self.support.key)

        self.assertEqual(
            [i.title for i in self.store.list_work_items(self.project.id, status="in_progress")],
            ["文章分页"],
        )
        self.assertEqual(
            [i.title for i in self.store.list_work_items(self.project.id, priority="high")],
            ["用户登录"],
        )
        self.assertEqual(
            [i.id for i in self.store.list_work_items(self.project.id, type="bug")], [bug.id]
        )
        self.assertEqual(
            [i.id for i in self.store.list_work_items(self.project.id, type=self.support.key)],
            [ticket.id],
        )
        # "all" 与不传等价；三种过滤可以叠加
        self.assertEqual(len(self.store.list_work_items(self.project.id, status="all", type="all")), 4)
        self.assertEqual(self.store.list_work_items(self.project.id, type="bug", priority="high"), [])

        with self.assertRaises(ValidationError):
            self.store.list_work_items(self.project.id, status="later")
        with self.assertRaises(ValidationError):
            self.store.list_work_items(self.project.id, type="nope")

    def test_list_keyword_matches_title_description_and_outcome(self):
        self.store.create_work_item(self.project.id, "用户登录", description="邮箱和密码")
        self.store.create_work_item(self.project.id, "文章分页", outcome="每页十条")
        self.store.create_work_item(self.project.id, "评论审核")

        def titles(keyword):
            return [i.title for i in self.store.list_work_items(self.project.id, keyword=keyword)]

        self.assertEqual(titles("登录"), ["用户登录"])
        self.assertEqual(titles("密码"), ["用户登录"])
        self.assertEqual(titles("十条"), ["文章分页"])
        self.assertEqual(titles("  登录  "), ["用户登录"])
        self.assertEqual(titles("不存在的词"), [])

    def test_keyword_wildcards_are_matched_literally(self):
        self.store.create_work_item(self.project.id, "完成度 100%")
        self.store.create_work_item(self.project.id, "完成度 1000")
        self.store.create_work_item(self.project.id, "下划线 _ 标题")
        self.assertEqual(
            [i.title for i in self.store.list_work_items(self.project.id, keyword="100%")],
            ["完成度 100%"],
        )
        self.assertEqual(
            [i.title for i in self.store.list_work_items(self.project.id, keyword="_")],
            ["下划线 _ 标题"],
        )

    def test_update(self):
        item = self.store.create_work_item(self.project.id, "用户登录")
        updated = self.store.update_work_item(
            item.id, title="  用户登录（邮箱）  ", status="done", outcome="能进入首页"
        )
        self.assertEqual(updated.title, "用户登录（邮箱）")
        self.assertEqual((updated.status, updated.outcome), ("done", "能进入首页"))
        self.assertEqual(updated.created_at, item.created_at)

    def test_update_keeps_timestamp_until_something_changes(self):
        item = self.store.create_work_item(self.project.id, "用户登录")
        with mock.patch("project_harness.storage._now", return_value="2030-01-01 00:00:00"):
            same = self.store.update_work_item(item.id, title="用户登录")
            self.assertEqual(same.updated_at, item.updated_at)
            changed = self.store.update_work_item(item.id, priority="high")
            self.assertEqual(changed.updated_at, "2030-01-01 00:00:00")

    def test_update_rejects_bad_input(self):
        item = self.store.create_work_item(self.project.id, "用户登录")

        # type 也是创建时定下的：想改它属于程序 bug，不静默忽略
        with self.assertRaises(ValueError):
            self.store.update_work_item(item.id, type="bug")
        with self.assertRaises(ValueError):
            self.store.update_work_item(item.id, colour="red")

        with self.assertRaises(ValidationError) as caught:
            self.store.update_work_item(item.id, title="  ")
        self.assertEqual(caught.exception.field, "title")

        with self.assertRaises(ValidationError):
            self.store.update_work_item(item.id, status="later")

        with self.assertRaises(NotFoundError):
            self.store.update_work_item("missing", title="x")

    def test_update_checks_the_date_order_after_the_change(self):
        item = self.store.create_work_item(
            self.project.id, "排期", start_at="2026-12-01", end_at="2026-12-31"
        )
        with self.assertRaises(ValidationError):
            self.store.update_work_item(item.id, start_at="2027-01-01")
        # 只改一个日期、结果仍然合法时没问题
        moved = self.store.update_work_item(item.id, end_at="2027-01-31")
        self.assertEqual((moved.start_at, moved.end_at), ("2026-12-01", "2027-01-31"))

    def test_delete_moves_item_to_recycle_bin(self):
        item = self.store.create_work_item(self.project.id, "用户登录")
        self.store.delete_work_item(item.id)
        # 软删除：列表里看不到，但回收站里能查到；再删视为不存在
        self.assertEqual(self.store.list_work_items(self.project.id), [])
        deleted = self.store.list_deleted_work_items(self.project.id)
        self.assertEqual([row.id for row in deleted], [item.id])
        self.assertTrue(deleted[0].deleted_at)
        with self.assertRaises(NotFoundError):
            self.store.delete_work_item(item.id)
        # 恢复后重新回到工单列表
        restored = self.store.restore_work_item(item.id)
        self.assertEqual(restored.deleted_at, "")
        self.assertEqual([row.id for row in self.store.list_work_items(self.project.id)], [item.id])
        self.assertEqual(self.store.list_deleted_work_items(self.project.id), [])
        # 彻底删除：物理移除，回收站也清空
        self.store.delete_work_item(item.id)
        self.store.purge_work_item(item.id)
        self.assertEqual(self.store.list_deleted_work_items(self.project.id), [])
        with self.assertRaises(NotFoundError):
            self.store.get_work_item(item.id)

    def test_item_stats(self):
        self.store.create_work_item(self.project.id, "用户登录")
        self.store.create_work_item(self.project.id, "文章分页", status="in_progress")
        self.store.create_work_item(self.project.id, "登录后白屏", type="bug", status="done")
        self.store.create_work_item(self.project.id, "导出失败", type=self.support.key)

        self.assertEqual(
            self.store.item_stats(self.project.id),
            {"todo": 2, "in_progress": 1, "done": 1, "cancelled": 0},
        )
        self.assertEqual(
            self.store.item_stats(self.project.id, type="requirement"),
            {"todo": 1, "in_progress": 1, "done": 0, "cancelled": 0},
        )
        self.assertEqual(
            self.store.item_stats(self.project.id, type="bug"),
            {"todo": 0, "in_progress": 0, "done": 1, "cancelled": 0},
        )
        # 空项目的每个状态都是 0，不是缺键
        other = self.store.create_project("工具站")
        self.assertEqual(
            self.store.item_stats(other.id),
            {"todo": 0, "in_progress": 0, "done": 0, "cancelled": 0},
        )

    def test_type_counts_lists_every_type_even_when_empty(self):
        self.store.create_work_item(self.project.id, "用户登录")
        self.store.create_work_item(self.project.id, "导出失败", type=self.support.key)
        self.assertEqual(
            self.store.type_counts(self.project.id),
            {"requirement": 1, "bug": 0, self.support.key: 1},
        )


class SettingTestCase(StoreTestCase):
    def test_set_and_clear(self):
        self.store.set_setting("theme", " dark ")
        self.assertEqual(self.store.get_settings(), {"theme": "dark"})
        self.store.set_setting("theme", "")
        self.assertEqual(self.store.get_settings(), {})

    def test_settings_survive_reopening(self):
        self.store.set_setting("show_archived", "1")
        self.store.set_setting("density", "compact")
        self.store.close()
        with Store(self.db_path) as store:
            self.assertEqual(store.get_settings(), {"show_archived": "1", "density": "compact"})

    def test_only_the_compact_density_is_stored(self):
        """默认的“舒适”就等于没有这项设置：界面上切回舒适会把它清掉。"""
        self.store.set_setting("density", "compact")
        self.assertEqual(self.store.get_settings(), {"density": "compact"})
        self.store.set_setting("density", "")
        self.assertEqual(self.store.get_settings(), {})

    def test_detail_width_bounds_normalization_and_clear(self):
        self.assertEqual(self.store.get_settings(), {})
        self.store.set_setting("detail_width", " 560 ")
        self.assertEqual(self.store.get_settings(), {"detail_width": "560"})
        self.store.close()
        with Store(self.db_path) as store:
            self.assertEqual(store.get_settings(), {"detail_width": "560"})
            store.set_setting("detail_width", "360")
            store.set_setting("detail_width", "720")
            self.assertEqual(store.get_settings(), {"detail_width": "720"})
            store.set_setting("detail_width", "")
            self.assertEqual(store.get_settings(), {})

    def test_detail_width_rejects_out_of_range_and_non_integers(self):
        for bad in ("359", "721", "0", "-480", "48.5", "480px", "abc"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    self.store.set_setting("detail_width", bad)
        self.assertEqual(self.store.get_settings(), {})

    def test_rejects_unknown_keys_and_values(self):
        with self.assertRaises(ValidationError):
            self.store.set_setting("font", "large")
        with self.assertRaises(ValidationError):
            self.store.set_setting("theme", "neon")
        with self.assertRaises(ValidationError):
            self.store.set_setting("density", "roomy")
        self.assertEqual(self.store.get_settings(), {})

    def test_app_name_is_trimmed_and_allows_safe_characters(self):
        self.store.set_setting("app_name", "  我的工作台 2.0  ")
        self.assertEqual(self.store.get_settings(), {"app_name": "我的工作台 2.0"})
        self.store.set_setting("app_name", "project-harness_v2")
        self.assertEqual(self.store.get_settings(), {"app_name": "project-harness_v2"})
        self.store.set_setting("app_name", "")
        self.assertEqual(self.store.get_settings(), {})

    def test_app_name_rejects_injection_and_markup(self):
        # 白名单挡掉引号、分号、尖括号、注释符等 SQL / HTML 注入会用到的字符；同时限制长度
        for bad in (
            "x'; DROP TABLE settings; --",
            'name" OR "1"="1',
            "a; DELETE FROM settings",
            "<script>alert(1)</script>",
            "a--b",
            "研发/运维",
            "名" * 25,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    self.store.set_setting("app_name", bad)
        self.assertEqual(self.store.get_settings(), {})
        # 表还在、其他设置不受影响：注入语句没有机会执行
        self.store.set_setting("theme", "dark")
        self.assertEqual(self.store.get_settings(), {"theme": "dark"})

    def test_app_icon_accepts_supported_image_formats(self):
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        gif = base64.b64encode(b"GIF89a" + b"\x00" * 12).decode()
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 12).decode()
        webp = base64.b64encode(b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 8).decode()
        svg = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"></svg>').decode()
        for mime, payload in (
            ("image/png", png), ("image/gif", gif), ("image/jpeg", jpeg),
            ("image/webp", webp), ("image/svg+xml", svg),
        ):
            with self.subTest(mime=mime):
                url = f"data:{mime};base64,{payload}"
                self.store.set_setting("app_icon", url)
                self.assertEqual(self.store.get_settings()["app_icon"], url)
        self.store.set_setting("app_icon", "")
        self.assertEqual(self.store.get_settings(), {})

    def test_app_icon_rejects_unsafe_or_malformed_input(self):
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        html = base64.b64encode(b"<script>alert(1)</script>").decode()
        svg_script = base64.b64encode(
            b'<svg onload="alert(1)" xmlns="http://www.w3.org/2000/svg"></svg>'
        ).decode()
        big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * (512 * 1024)).decode()
        for bad in (
            "https://example.com/icon.png",
            f"data:text/html;base64,{html}",
            f"data:image/png;base64,{html}",  # 声明是 PNG 但文件头不是
            f"data:image/png;base64,{big}",  # 超过 512 KB
            f"data:image/svg+xml;base64,{svg_script}",  # SVG 里带脚本
            "data:image/png;base64,***",  # 不是合法的 base64
            f"data:image/png,{png}",  # 不是 base64 data URL
        ):
            with self.subTest(bad=bad[:40]):
                with self.assertRaises(ValidationError):
                    self.store.set_setting("app_icon", bad)
        self.assertEqual(self.store.get_settings(), {})

    def test_terminal_theme_roundtrips_normalized_json(self):
        payload = json.dumps({
            "fontFamily": "  JetBrains Mono  ",
            "fontSize": 15,
            "theme": {"background": "#123456", "foreground": "#ABCDEF", "bogus": "#000000"},
        })
        self.store.set_setting("terminal_theme", payload)
        saved = self.store.get_settings()["terminal_theme"]
        self.assertEqual(json.loads(saved), {
            "fontFamily": "JetBrains Mono",
            "fontSize": 15,
            "theme": {"background": "#123456", "foreground": "#ABCDEF"},
        })
        self.store.set_setting("terminal_theme", "")
        self.assertEqual(self.store.get_settings(), {})

    def test_terminal_theme_rejects_bad_input(self):
        for bad in (
            "not json",
            "[1, 2, 3]",  # 不是对象
            json.dumps({"fontSize": 100}),  # 字号越界
            json.dumps({"fontSize": "13"}),  # 字号不是整数
            json.dumps({"fontSize": True}),  # bool 不算整数
            json.dumps({"fontFamily": 123}),  # 字体不是字符串
            json.dumps({"theme": {"red": "red"}}),  # 颜色不是十六进制
            json.dumps({"theme": {"red": "#12"}}),  # 十六进制位数不对
            json.dumps({"theme": []}),  # theme 不是对象
        ):
            with self.subTest(bad=bad[:30]):
                with self.assertRaises(ValidationError):
                    self.store.set_setting("terminal_theme", bad)
        self.assertEqual(self.store.get_settings(), {})


class MigrationTestCase(unittest.TestCase):
    """旧版本的 requirements 表要能原地升级成 work_items。"""

    def make_legacy_db(self, kind_column=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        try:
            if kind_column:
                conn.executescript(LEGACY_SCHEMA)
            else:
                # 更老的版本没有 kind 列，也没有起止日期
                conn.executescript(
                    LEGACY_SCHEMA.replace("    kind        TEXT NOT NULL DEFAULT 'requirement',\n", "")
                    .replace("    start_at    TEXT NOT NULL DEFAULT '',\n", "")
                    .replace("    end_at      TEXT NOT NULL DEFAULT '',\n", "")
                    .replace("UNIQUE (project_id, kind, number)", "UNIQUE (project_id, number)")
                )
            conn.execute(
                "INSERT INTO projects (id, name, description, created_at, updated_at) "
                "VALUES ('p1', '博客系统', '个人博客', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
            rows = [
                ("r1", "requirement", 1, "用户登录", "能进入首页"),
                ("r2", "bug", 1, "登录后白屏", "能正常进入首页"),
                ("r3", "requirement", 2, "文章分页", "每页十条"),
            ]
            for index, (item_id, kind, number, title, acceptance) in enumerate(rows):
                if kind_column:
                    conn.execute(
                        "INSERT INTO requirements (id, project_id, kind, number, title, "
                        "description, acceptance, priority, start_at, end_at, created_at, "
                        "updated_at) VALUES (?, 'p1', ?, ?, ?, '', ?, 'high', '2026-02-01', "
                        "'2026-02-28', '2026-01-02 00:00:00', '2026-01-03 00:00:00')",
                        (item_id, kind, number, title, acceptance),
                    )
                else:
                    # 没有 kind 列时编号是项目内唯一的，得错开
                    conn.execute(
                        "INSERT INTO requirements (id, project_id, number, title, description, "
                        "acceptance, priority, created_at, updated_at) "
                        "VALUES (?, 'p1', ?, ?, '', ?, 'high', '2026-01-02 00:00:00', "
                        "'2026-01-03 00:00:00')",
                        (item_id, index + 1, title, acceptance),
                    )
            conn.commit()
        finally:
            conn.close()
        return db_path

    def test_requirements_become_work_items(self):
        db_path = self.make_legacy_db()
        with Store(db_path) as store:
            self.assertEqual(
                sorted(i.ref for i in store.list_work_items("p1")),
                ["BUG-001", "REQ-001", "REQ-002"],
            )
            login = store.list_work_items("p1", type="requirement")[0]
            self.assertEqual((login.title, login.outcome), ("用户登录", "能进入首页"))
            self.assertEqual(login.priority, "high")
            self.assertEqual(login.created_at, "2026-01-02 00:00:00")
            self.assertEqual((login.start_at, login.end_at), ("2026-02-01", "2026-02-28"))
            self.assertEqual(store.get_project("p1").name, "博客系统")
            self.assertEqual(store.list_projects()[0].total, 3)

        names = table_names(db_path)
        self.assertNotIn("requirements", names)
        self.assertNotIn("requirements_legacy", names)
        self.assertEqual(scalar(db_path, "SELECT COUNT(*) FROM work_items"), 3)

    def test_databases_without_a_kind_column_all_become_requirements(self):
        db_path = self.make_legacy_db(kind_column=False)
        with Store(db_path) as store:
            items = store.list_work_items("p1")
            self.assertEqual([i.ref for i in items], ["REQ-001", "REQ-002", "REQ-003"])
            self.assertEqual({i.type for i in items}, {"requirement"})
            self.assertEqual((items[0].start_at, items[0].end_at), ("", ""))

    def test_a_failed_migration_leaves_the_old_table_untouched(self):
        db_path = self.make_legacy_db()
        # 预先占住改名后的名字，让 RENAME 失败
        execute(db_path, "CREATE TABLE requirements_legacy (id TEXT)")

        with self.assertRaises(sqlite3.OperationalError):
            Store(db_path)

        self.assertIn("requirements", table_names(db_path))
        self.assertEqual(scalar(db_path, "SELECT COUNT(*) FROM requirements"), 3)
        # 没有搬过去一部分数据
        self.assertEqual(scalar(db_path, "SELECT COUNT(*) FROM work_items"), 0)

    def test_a_failed_migration_does_not_hold_the_database_file(self):
        db_path = self.make_legacy_db()
        execute(db_path, "CREATE TABLE requirements_legacy (id TEXT)")
        with self.assertRaises(sqlite3.OperationalError):
            Store(db_path)
        # 连接已关闭，可以再打开（删掉冲突的表之后就能正常升级）
        execute(db_path, "DROP TABLE requirements_legacy")
        with Store(db_path) as store:
            self.assertEqual(len(store.list_work_items("p1")), 3)

    def test_foreign_keys_are_back_on_after_migrating(self):
        db_path = self.make_legacy_db()
        with Store(db_path) as store:
            project = store.create_project("工具站")
            store.create_work_item(project.id, "批量导入")
            store.delete_project(project.id)
            self.assertEqual(scalar(db_path, "SELECT COUNT(*) FROM work_items"), 3)
            with self.assertRaises(sqlite3.IntegrityError):
                store._conn.execute(
                    "INSERT INTO work_items (id, project_id, type, number, title, created_at, "
                    "updated_at) VALUES ('x', 'nope', 'requirement', 1, 't', '', '')"
                )


class ConcurrencyTestCase(StoreTestCase):
    def test_parallel_creates_get_distinct_numbers(self):
        project = self.store.create_project("博客系统")
        errors = []

        def work(index):
            try:
                for n in range(5):
                    self.store.create_work_item(project.id, f"工单 {index}-{n}")
            except Exception as exc:  # pragma: no cover - 失败时用来定位
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        numbers = sorted(i.number for i in self.store.list_work_items(project.id))
        self.assertEqual(numbers, list(range(1, 21)))


class TestManagementTestCase(unittest.TestCase):
    """测试管理：编号、步骤、计划清单、执行结果与缺陷回链。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "tests.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("商城")

    def test_tables_are_created(self):
        self.assertTrue(
            {"test_cases", "test_case_steps", "test_plans", "test_runs"} <= table_names(self.store.db_path)
        )

    def test_numbers_follow_the_project(self):
        first = self.store.create_test_case(self.project.id, "登录成功")
        second = self.store.create_test_case(self.project.id, "登录失败")
        self.assertEqual((first.ref, second.ref), ("TC-001", "TC-002"))
        other = self.store.create_project("另一个")
        self.assertEqual(self.store.create_test_case(other.id, "独立编号").ref, "TC-001")

    def test_steps_are_rows_and_blank_ones_are_dropped(self):
        case = self.store.create_test_case(
            self.project.id,
            "下单",
            steps=[
                {"action": "选中商品", "expected": "进入详情"},
                {"action": "", "expected": ""},
                {"action": "付款", "expected": "订单完成"},
            ],
        )
        self.assertEqual([(step.position, step.action) for step in case.steps],
                         [(1, "选中商品"), (2, "付款")])
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM test_case_steps"), 2)

    def test_updating_without_steps_keeps_them(self):
        case = self.store.create_test_case(self.project.id, "下单", steps=[{"action": "付款"}])
        renamed = self.store.update_test_case(case.id, title="下单（改）")
        self.assertEqual(len(renamed.steps), 1)
        self.assertEqual(self.store.update_test_case(case.id, steps=[]).steps, [])

    def test_case_validation(self):
        with self.assertRaises(ValidationError):
            self.store.create_test_case(self.project.id, "   ")
        with self.assertRaises(ValidationError):
            self.store.create_test_case(self.project.id, "x", status="done")
        with self.assertRaises(ValidationError):
            self.store.create_test_case(self.project.id, "x", priority="urgent")
        # 上限 100 步（两头都空的行会先被丢掉，所以要拿有内容的行来撑）
        with self.assertRaises(ValidationError):
            self.store.create_test_case(
                self.project.id, "x", steps=[{"action": f"第{i}步"} for i in range(101)]
            )
        with self.assertRaises(NotFoundError):
            self.store.create_test_case("nope", "x")

    def test_search_covers_precondition_and_steps(self):
        self.store.create_test_case(
            self.project.id, "登录", precondition="已注册", steps=[{"action": "点登录"}]
        )
        self.store.create_test_case(self.project.id, "下单")
        self.assertEqual([c.ref for c in self.store.list_test_cases(self.project.id, keyword="已注册")], ["TC-001"])
        self.assertEqual([c.ref for c in self.store.list_test_cases(self.project.id, keyword="点登录")], ["TC-001"])
        # 通配符要被转义，不能当成“匹配所有”
        self.assertEqual(self.store.list_test_cases(self.project.id, keyword="%"), [])

    def test_plan_names_are_unique_inside_a_project(self):
        self.store.create_test_plan(self.project.id, "第一轮")
        with self.assertRaises(DuplicateNameError):
            self.store.create_test_plan(self.project.id, "第一轮")

    def test_plan_dates(self):
        with self.assertRaises(ValidationError):
            self.store.create_test_plan(
                self.project.id, "第一轮", start_at="2026-12-20", end_at="2026-12-01"
            )
        with self.assertRaises(ValidationError):
            self.store.create_test_plan(self.project.id, "第一轮", start_at="2026/12/20")

    def test_plan_cases_must_share_the_project(self):
        other = self.store.create_project("另一个")
        stray = self.store.create_test_case(other.id, "别的项目")
        with self.assertRaises(ValidationError):
            self.store.create_test_plan(self.project.id, "第一轮", case_ids=[stray.id])
        with self.assertRaises(NotFoundError):
            self.store.create_test_plan(self.project.id, "第一轮", case_ids=["nope"])

    def test_set_plan_cases_keeps_results(self):
        first = self.store.create_test_case(self.project.id, "A")
        second = self.store.create_test_case(self.project.id, "B")
        plan = self.store.create_test_plan(self.project.id, "第一轮", case_ids=[first.id, second.id])
        self.store.set_test_run(plan.id, first.id, "passed")
        runs = self.store.set_plan_cases(plan.id, [first.id])
        self.assertEqual([(run.case_ref, run.result) for run in runs], [("TC-001", "passed")])
        plan = self.store.get_test_plan(plan.id)
        self.assertEqual((plan.total, plan.passed), (1, 1))

    def test_run_results_and_progress(self):
        case = self.store.create_test_case(self.project.id, "登录")
        plan = self.store.create_test_plan(self.project.id, "第一轮", case_ids=[case.id])
        self.assertEqual(plan.status, "pending")

        run = self.store.set_test_run(plan.id, case.id, "failed", note="按钮没反应")
        self.assertEqual((run.result, run.result_label, run.note), ("failed", "失败", "按钮没反应"))
        self.assertTrue(run.executed_at)
        self.assertEqual(self.store.get_test_plan(plan.id).status, "running")

        # note 传 None 保留原备注；退回未执行会把执行时间清掉
        kept = self.store.set_test_run(plan.id, case.id, "blocked")
        self.assertEqual(kept.note, "按钮没反应")
        back = self.store.set_test_run(plan.id, case.id, "untested")
        self.assertEqual((back.result, back.executed_at), ("untested", ""))
        progress = self.store.plan_progress(plan.id)
        self.assertEqual(
            (progress["total"], progress["untested"], progress["executed"]), (1, 1, 0)
        )

    def test_unknown_result_is_rejected(self):
        case = self.store.create_test_case(self.project.id, "登录")
        plan = self.store.create_test_plan(self.project.id, "第一轮", case_ids=[case.id])
        with self.assertRaises(ValidationError):
            self.store.set_test_run(plan.id, case.id, "done")
        with self.assertRaises(NotFoundError):
            self.store.set_test_run(plan.id, "nope", "passed")

    def test_failed_run_links_a_bug_item(self):
        case = self.store.create_test_case(self.project.id, "登录")
        plan = self.store.create_test_plan(self.project.id, "第一轮", case_ids=[case.id])
        self.store.set_test_run(plan.id, case.id, "failed")
        bug = self.store.create_work_item(self.project.id, "登录按钮无响应", type="bug")
        run = self.store.link_run_bug(plan.id, case.id, bug.id)
        self.assertEqual(run.bug_ref, bug.ref)
        # 工单彻底删除时执行记录留着，只把引用清空
        self.store.purge_work_item(bug.id)
        self.assertEqual(self.store.get_test_run(plan.id, case.id).bug_ref, "")
        with self.assertRaises(NotFoundError):
            self.store.link_run_bug(plan.id, case.id, "nope")

    def test_deleting_a_project_takes_the_tests_with_it(self):
        case = self.store.create_test_case(self.project.id, "登录", steps=[{"action": "打开"}])
        self.store.create_test_plan(self.project.id, "第一轮", case_ids=[case.id])
        self.store.delete_project(self.project.id)
        for table in ("test_cases", "test_case_steps", "test_plans", "test_runs"):
            self.assertEqual(
                scalar(self.store.db_path, f"SELECT COUNT(*) FROM {table}"), 0, table
            )

    def test_deleting_a_case_takes_its_steps_and_runs(self):
        case = self.store.create_test_case(self.project.id, "登录", steps=[{"action": "打开"}])
        plan = self.store.create_test_plan(self.project.id, "第一轮", case_ids=[case.id])
        self.store.delete_test_case(case.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM test_case_steps"), 0)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM test_runs"), 0)
        self.assertEqual(self.store.get_test_plan(plan.id).total, 0)

    def test_case_counts_by_status(self):
        self.store.create_test_case(self.project.id, "A")
        self.store.create_test_case(self.project.id, "B", status="draft")
        self.store.create_test_case(self.project.id, "C", status="deprecated")
        self.assertEqual(
            self.store.test_case_counts(self.project.id),
            {"draft": 1, "ready": 1, "deprecated": 1},
        )

    def test_new_case_lands_in_the_default_plan(self):
        first = self.store.create_test_case(self.project.id, "登录成功")
        plans = self.store.list_test_plans(self.project.id)
        self.assertEqual([plan.name for plan in plans], ["默认计划"])
        self.assertEqual(plans[0].total, 1)
        self.assertEqual([run.case_id for run in self.store.list_test_runs(plans[0].id)], [first.id])

        # 第二条用例复用同一个默认计划，不会每建一条用例就多一个计划
        self.store.create_test_case(self.project.id, "下单失败")
        plans = self.store.list_test_plans(self.project.id)
        self.assertEqual(len(plans), 1)
        self.assertEqual(
            [run.case_ref for run in self.store.list_test_runs(plans[0].id)], ["TC-001", "TC-002"]
        )
        # 用户自建的计划照旧；默认计划只负责兜住新用例
        own = self.store.create_test_plan(self.project.id, "回归", case_ids=[first.id])
        self.store.create_test_case(self.project.id, "改密码")
        self.assertEqual(self.store.get_test_plan(own.id).total, 1)
        self.assertEqual(self.store.get_test_plan(plans[0].id).total, 3)

    def test_default_plan_is_reused_by_name(self):
        # 手工先建一个同名计划：新用例直接挂进去，不再重复创建
        plan = self.store.create_test_plan(self.project.id, "默认计划")
        self.store.create_test_case(self.project.id, "登录")
        self.assertEqual(len(self.store.list_test_plans(self.project.id)), 1)
        self.assertEqual(self.store.get_test_plan(plan.id).total, 1)
        # 校验失败的用例不会留下默认计划
        with self.assertRaises(ValidationError):
            self.store.create_test_case(self.project.id, "   ")
        self.assertEqual(len(self.store.list_test_plans(self.project.id)), 1)
        self.assertEqual(self.store.get_test_plan(plan.id).total, 1)

    def test_plans_are_listed_newest_first(self):
        first = self.store.create_test_plan(self.project.id, "第一轮")
        second = self.store.create_test_plan(self.project.id, "第二轮")
        self.assertEqual([plan.name for plan in self.store.list_test_plans(self.project.id)],
                         ["第二轮", "第一轮"])
        self.assertNotEqual(first.id, second.id)


class ProjectFileTestCase(unittest.TestCase):
    """项目资料：本机路径引用、虚拟相对路径、一次性快照的约束。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "files.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")

    def test_create_normalizes_vpath_and_keeps_real_path(self):
        file = self.store.create_project_file(
            self.project.id, "D:/docs/a.pdf", "\\设计稿\\v1\\a.pdf\\", note="首页稿", size=42
        )
        self.assertEqual(file.vpath, "设计稿/v1/a.pdf")
        self.assertEqual(file.path, str(Path("D:/docs/a.pdf").resolve()))
        self.assertEqual(file.note, "首页稿")
        self.assertEqual(file.size, 42)
        self.assertEqual(self.store.get_project_file(file.id), file)
        columns = {row[1] for row in self.store._conn.execute("PRAGMA table_info(project_files)")}
        self.assertNotIn("item_id", columns)

    def test_path_and_vpath_are_each_unique_case_insensitively(self):
        self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "设计稿/a.pdf")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_file(self.project.id, "d:/DOCS/A.PDF", "别的/a.pdf")
        self.assertEqual(ctx.exception.field, "path")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_file(self.project.id, "D:/docs/b.pdf", "设计稿/A.PDF")
        self.assertEqual(ctx.exception.field, "vpath")

    def test_invalid_vpath_and_size_are_rejected(self):
        for bad in ("", "设计稿//a.pdf", "../a.pdf", "设计稿/../a.pdf", "a:b.pdf"):
            with self.subTest(vpath=bad), self.assertRaises(ValidationError) as ctx:
                self.store.create_project_file(self.project.id, "D:/docs/a.pdf", bad)
            self.assertEqual(ctx.exception.field, "vpath")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "a.pdf", size=-1)
        self.assertEqual(ctx.exception.field, "size")

    def test_update_vpath_and_note(self):
        file = self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "a.pdf")
        updated = self.store.update_project_file(
            file.id, vpath="设计稿/a.pdf", note="最终版"
        )
        self.assertEqual(updated.vpath, "设计稿/a.pdf")
        self.assertEqual(updated.note, "最终版")
        # 资料只挂项目，删除项目里的工单不会影响资料记录
        item = self.store.create_work_item(self.project.id, "登录页")
        self.store.delete_work_item(item.id)
        self.assertEqual(self.store.get_project_file(file.id), updated)

    def test_update_note_only(self):
        """右栏只改备注时，虚拟路径不动，备注能清空也能重写。"""
        file = self.store.create_project_file(
            self.project.id, "D:/docs/a.pdf", "设计稿/a.pdf", note="初稿"
        )
        updated = self.store.update_project_file(file.id, note="定稿：已评审")
        self.assertEqual(updated.vpath, "设计稿/a.pdf")
        self.assertEqual(updated.path, file.path)
        self.assertEqual(updated.note, "定稿：已评审")
        self.assertEqual(self.store.get_project_file(file.id), updated)
        cleared = self.store.update_project_file(file.id, note="")
        self.assertEqual(cleared.note, "")
        self.assertEqual(self.store.get_project_file(file.id), cleared)

    def test_update_rejects_work_item_field(self):
        file = self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "a.pdf")
        with self.assertRaises(ValueError):
            self.store.update_project_file(file.id, item_id="x")

    def test_relocate_changes_only_real_path(self):
        file = self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "设计稿/a.pdf")
        moved = self.store.relocate_project_file(file.id, "D:/archive/a.pdf")
        self.assertEqual(moved.path, str(Path("D:/archive/a.pdf").resolve()))
        self.assertEqual(moved.vpath, "设计稿/a.pdf")
        with self.assertRaises(ValidationError) as ctx:
            self.store.relocate_project_file(file.id, "")
        self.assertEqual(ctx.exception.field, "path")

    def test_list_sorts_by_vpath_and_filters(self):
        self.store.create_project_file(self.project.id, "D:/docs/b.pdf", "设计稿/b.pdf")
        a = self.store.create_project_file(
            self.project.id, "D:/docs/a.pdf", "需求/a.pdf", note="接口说明"
        )
        files = self.store.list_project_files(self.project.id)
        self.assertEqual([f.vpath for f in files], ["设计稿/b.pdf", "需求/a.pdf"])
        self.assertEqual(
            [f.id for f in self.store.list_project_files(self.project.id, keyword="接口")], [a.id]
        )

    def test_deleting_project_cascades_files(self):
        self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "a.pdf")
        self.store.delete_project(self.project.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM project_files"), 0)


class ProjectFolderTestCase(unittest.TestCase):
    """虚拟文件夹：允许空文件夹落库，祖先自动补齐，删除连同内容一起移除。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")

    def test_create_normalizes_and_auto_fills_ancestors(self):
        folder = self.store.create_project_folder(self.project.id, "\\产品资料\\设计稿\\")
        self.assertEqual(folder.path, "产品资料/设计稿")
        paths = [f.path for f in self.store.list_project_folders(self.project.id)]
        self.assertEqual(paths, ["产品资料", "产品资料/设计稿"])

    def test_duplicate_folder_is_rejected_case_insensitively(self):
        self.store.create_project_folder(self.project.id, "设计稿/v1")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_folder(self.project.id, "设计稿/V1")
        self.assertEqual(ctx.exception.field, "path")
        # 已补齐的祖先层级再显式新建同样算重复
        with self.assertRaises(ValidationError):
            self.store.create_project_folder(self.project.id, "设计稿")

    def test_invalid_folder_path_is_rejected(self):
        for bad in ("", "a//b", "../x", "设计稿/../v1", "a:b"):
            with self.subTest(path=bad), self.assertRaises(ValidationError) as ctx:
                self.store.create_project_folder(self.project.id, bad)
            self.assertEqual(ctx.exception.field, "path")

    def test_files_auto_create_folder_rows(self):
        self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "设计稿/v1/a.pdf")
        paths = [f.path for f in self.store.list_project_folders(self.project.id)]
        self.assertEqual(paths, ["设计稿", "设计稿/v1"])
        # 根目录的资料不产生文件夹行
        self.store.create_project_file(self.project.id, "D:/docs/b.pdf", "b.pdf")
        paths = [f.path for f in self.store.list_project_folders(self.project.id)]
        self.assertEqual(paths, ["设计稿", "设计稿/v1"])

    def test_update_file_vpath_fills_new_ancestors(self):
        file = self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "a.pdf")
        self.store.update_project_file(file.id, vpath="归档/2024/a.pdf")
        paths = [f.path for f in self.store.list_project_folders(self.project.id)]
        self.assertEqual(paths, ["归档", "归档/2024"])

    def test_delete_folder_removes_descendants_and_files(self):
        folder = self.store.create_project_folder(self.project.id, "产品资料")
        self.store.create_project_folder(self.project.id, "产品资料/设计稿")
        self.store.create_project_folder(self.project.id, "其他")
        self.store.create_project_file(self.project.id, "D:/docs/a.pdf", "产品资料/设计稿/a.pdf")
        self.store.create_project_file(self.project.id, "D:/docs/b.pdf", "其他/b.pdf")
        removed = self.store.delete_project_folder(folder.id)
        self.assertEqual(removed, {"folders": 2, "files": 1})
        self.assertEqual(
            [f.path for f in self.store.list_project_folders(self.project.id)], ["其他"]
        )
        self.assertEqual(
            [f.vpath for f in self.store.list_project_files(self.project.id)], ["其他/b.pdf"]
        )
        with self.assertRaises(NotFoundError):
            self.store.delete_project_folder(folder.id)

    def test_list_folders_filters_by_keyword(self):
        self.store.create_project_folder(self.project.id, "产品资料/设计稿")
        self.store.create_project_folder(self.project.id, "归档")
        paths = [f.path for f in self.store.list_project_folders(self.project.id, keyword="设计")]
        self.assertEqual(paths, ["产品资料/设计稿"])

    def test_deleting_project_cascades_folders(self):
        self.store.create_project_folder(self.project.id, "设计稿")
        self.store.delete_project(self.project.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM project_folders"), 0)


class WorkItemClosureTestCase(unittest.TestCase):
    """P0 闭环：工单↔用例关联、验收命令配置、只读运行记录。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "closure.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")
        self.item = self.store.create_work_item(self.project.id, "用户登录")
        self.case = self.store.create_test_case(self.project.id, "邮箱登录成功")

    def test_tables_are_created(self):
        names = table_names(self.store.db_path)
        self.assertTrue(
            {"work_item_cases", "work_item_files", "item_verifications", "item_runs"} <= names,
        )

    def test_link_lists_and_reverse_lookup(self):
        linked = self.store.link_work_item_case(self.item.id, self.case.id)
        self.assertEqual(linked.case_ref, "TC-001")
        self.assertEqual(linked.case_title, "邮箱登录成功")
        self.assertEqual([c.case_id for c in self.store.list_work_item_cases(self.item.id)], [self.case.id])
        self.assertEqual([i.id for i in self.store.list_case_work_items(self.case.id)], [self.item.id])
        # 幂等：重复关联不报错、不重复
        self.store.link_work_item_case(self.item.id, self.case.id)
        self.assertEqual(len(self.store.list_work_item_cases(self.item.id)), 1)

    def test_link_rejects_cross_project_case(self):
        other = self.store.create_project("另一个项目")
        foreign = self.store.create_test_case(other.id, "别项目的用例")
        with self.assertRaises(ValidationError) as ctx:
            self.store.link_work_item_case(self.item.id, foreign.id)
        self.assertEqual(ctx.exception.field, "case_id")
        self.assertEqual(self.store.list_work_item_cases(self.item.id), [])

    def test_unlink_and_cascade_on_delete(self):
        self.store.link_work_item_case(self.item.id, self.case.id)
        self.store.unlink_work_item_case(self.item.id, self.case.id)
        self.assertEqual(self.store.list_work_item_cases(self.item.id), [])
        # 幂等解除
        self.store.unlink_work_item_case(self.item.id, self.case.id)
        # 彻底删除工单级联清理关联
        self.store.link_work_item_case(self.item.id, self.case.id)
        self.store.purge_work_item(self.item.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM work_item_cases"), 0)
        # 删用例同样级联清理
        item2 = self.store.create_work_item(self.project.id, "文章分页")
        self.store.link_work_item_case(item2.id, self.case.id)
        self.store.delete_test_case(self.case.id)
        self.assertEqual(self.store.list_work_item_cases(item2.id), [])

    def test_verification_save_clear_and_defaults(self):
        saved = self.store.save_item_verification(self.item.id, command="python -m pytest", runner=".venv")
        self.assertEqual((saved.command, saved.runner), ("python -m pytest", ".venv"))
        self.assertEqual(saved.last_result, "")
        self.assertEqual(self.store.get_item_verification(self.item.id).command, "python -m pytest")
        cleared = self.store.save_item_verification(self.item.id, command="")
        self.assertEqual(cleared.command, "")
        # 没配置过的工单返回空记录
        other = self.store.create_work_item(self.project.id, "没配验收")
        self.assertEqual(self.store.get_item_verification(other.id).command, "")

    def test_verification_command_length_and_result_choice(self):
        with self.assertRaises(ValidationError) as ctx:
            self.store.save_item_verification(self.item.id, command="x" * 501)
        self.assertEqual(ctx.exception.field, "command")
        with self.assertRaises(ValidationError) as ctx:
            self.store.save_item_verification(self.item.id, last_result="ok")
        self.assertEqual(ctx.exception.field, "last_result")

    def test_item_runs_are_append_only_and_cascade(self):
        run = self.store.append_item_run(self.item.id, "verify", snapshot="all good", result="passed", elapsed_ms=120)
        self.assertEqual((run.kind, run.result, run.elapsed_ms), ("verify", "passed", 120))
        self.assertEqual(run.kind_label, "验收执行")
        self.store.append_item_run(self.item.id, "handoff", snapshot="交接包")
        runs = self.store.list_item_runs(self.item.id)
        self.assertEqual([r.kind for r in runs], ["handoff", "verify"])  # 倒序
        self.assertEqual(runs[1].created_at, run.created_at)
        # 未知类型 / 非法结果
        with self.assertRaises(ValidationError) as ctx:
            self.store.append_item_run(self.item.id, "deploy")
        self.assertEqual(ctx.exception.field, "kind")
        with self.assertRaises(ValidationError) as ctx:
            self.store.append_item_run(self.item.id, "verify", result="ok")
        self.assertEqual(ctx.exception.field, "result")
        # 彻底删除工单级联清理
        self.store.purge_work_item(self.item.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM item_runs"), 0)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM item_verifications"), 0)

    def test_snapshot_is_truncated(self):
        run = self.store.append_item_run(self.item.id, "verify", snapshot="x" * 5000, result="passed")
        self.assertEqual(len(run.snapshot), 4000)


class WorkItemFileLinkTestCase(unittest.TestCase):
    """工单 ↔ 参考文档关联：文件本体在项目级资料里，这里只记关系。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "links.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")
        self.item = self.store.create_work_item(self.project.id, "用户登录")
        self.file = self.store.create_project_file(
            self.project.id, "D:/docs/a.pdf", "参考文档/REQ-001/a.pdf"
        )

    def test_link_list_and_unlink(self):
        self.store.link_work_item_file(self.item.id, self.file.id)
        files = self.store.list_work_item_files(self.item.id)
        self.assertEqual([f.id for f in files], [self.file.id])
        # 幂等：重复关联不报错、不重复
        self.store.link_work_item_file(self.item.id, self.file.id)
        self.assertEqual(len(self.store.list_work_item_files(self.item.id)), 1)
        self.store.unlink_work_item_file(self.item.id, self.file.id)
        self.assertEqual(self.store.list_work_item_files(self.item.id), [])
        # 幂等解除
        self.store.unlink_work_item_file(self.item.id, self.file.id)

    def test_link_rejects_cross_project_file(self):
        other = self.store.create_project("另一个项目")
        foreign = self.store.create_project_file(other.id, "D:/docs/b.pdf", "b.pdf")
        with self.assertRaises(ValidationError) as ctx:
            self.store.link_work_item_file(self.item.id, foreign.id)
        self.assertEqual(ctx.exception.field, "file_id")
        self.assertEqual(self.store.list_work_item_files(self.item.id), [])

    def test_soft_delete_keeps_links_purge_cascades(self):
        self.store.link_work_item_file(self.item.id, self.file.id)
        # 软删除：关联保留，恢复后仍可见
        self.store.delete_work_item(self.item.id)
        self.assertEqual(
            scalar(self.store.db_path, "SELECT COUNT(*) FROM work_item_files"), 1
        )
        self.store.restore_work_item(self.item.id)
        self.assertEqual(len(self.store.list_work_item_files(self.item.id)), 1)
        # 彻底删除工单：级联清理关联，资料登记记录不动
        self.store.purge_work_item(self.item.id)
        self.assertEqual(
            scalar(self.store.db_path, "SELECT COUNT(*) FROM work_item_files"), 0
        )
        self.assertEqual(
            scalar(self.store.db_path, "SELECT COUNT(*) FROM project_files"), 1
        )

    def test_deleting_file_cascades_links(self):
        self.store.link_work_item_file(self.item.id, self.file.id)
        # 移除资料登记记录：级联解除关联，不碰本机文件与工单
        self.store.delete_project_file(self.file.id)
        self.assertEqual(self.store.list_work_item_files(self.item.id), [])

    def test_find_project_file_by_path_is_case_insensitive(self):
        found = self.store.find_project_file_by_path(self.project.id, "d:/DOCS/A.PDF")
        self.assertIsNotNone(found)
        self.assertEqual(found.id, self.file.id)
        self.assertIsNone(
            self.store.find_project_file_by_path(self.project.id, "D:/docs/none.pdf")
        )


class IterationTestCase(unittest.TestCase):
    """P1-R01：迭代 / 里程碑时间盒。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "iterations.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")

    def test_tables_are_created(self):
        self.assertTrue({"iterations", "item_links", "activities"} <= table_names(self.store.db_path))

    def test_create_assign_and_delete_clears(self):
        it = self.store.create_iteration(self.project.id, "Sprint 1", kind="iteration",
                                         start_at="2026-12-01", end_at="2026-12-14",
                                         description="首个迭代，交付登录")
        self.assertEqual(it.kind_label, "迭代")
        self.assertEqual(it.description, "首个迭代，交付登录")
        item = self.store.create_work_item(self.project.id, "用户登录", iteration_id=it.id)
        self.assertEqual(item.iteration_id, it.id)
        # 名称唯一
        with self.assertRaises(DuplicateNameError):
            self.store.create_iteration(self.project.id, "Sprint 1")
        # 删除时间盒 → 工单保留、归属清空
        self.store.delete_iteration(it.id)
        item = self.store.get_work_item(item.id)
        self.assertEqual(item.iteration_id, "")
        self.assertEqual(self.store.list_iterations(self.project.id), [])

    def test_update_iteration_fields(self):
        it = self.store.create_iteration(self.project.id, "Sprint 1")
        updated = self.store.update_iteration(
            it.id, name="Sprint 1 改", start_at="2026-12-01", end_at="2026-12-20",
            description="补充备注",
        )
        self.assertEqual(updated.name, "Sprint 1 改")
        self.assertEqual(updated.start_at, "2026-12-01")
        self.assertEqual(updated.end_at, "2026-12-20")
        self.assertEqual(updated.description, "补充备注")

    def test_old_iterations_get_description_column(self):
        # 旧库：手动建不含 description 的 iterations，再打开应补上该列
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "legacy_iter.db"
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE iterations ("
            "id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL, "
            "kind TEXT NOT NULL DEFAULT 'iteration', "
            "start_at TEXT NOT NULL DEFAULT '', end_at TEXT NOT NULL DEFAULT '', "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE (project_id, name))"
        )
        conn.commit()
        conn.close()
        store = Store(db)
        self.addCleanup(store.close)
        conn = sqlite3.connect(str(db))
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(iterations)")}
        finally:
            conn.close()
        self.assertIn("description", columns)

    def test_iteration_ref_validation(self):
        other = self.store.create_project("另一个项目")
        foreign = self.store.create_iteration(other.id, "别项目迭代")
        with self.assertRaises(ValidationError):
            self.store.create_work_item(self.project.id, "跨项目", iteration_id=foreign.id)
        with self.assertRaises(NotFoundError):
            self.store.create_work_item(self.project.id, "不存在", iteration_id="nope")
        # kind 校验
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_iteration(self.project.id, "bad", kind="epic")
        self.assertEqual(ctx.exception.field, "kind")

    def test_list_filter_by_iteration(self):
        it = self.store.create_iteration(self.project.id, "Sprint 1")
        in_it = self.store.create_work_item(self.project.id, "在迭代里", iteration_id=it.id)
        out = self.store.create_work_item(self.project.id, "不在迭代里")
        self.assertEqual([i.id for i in self.store.list_work_items(self.project.id, iteration_id=it.id)], [in_it.id])
        self.assertEqual([i.id for i in self.store.list_work_items(self.project.id, iteration_id="")], [out.id])
        self.assertEqual(len(self.store.list_work_items(self.project.id)), 2)

    def test_old_database_gets_new_columns(self):
        # 旧库：手动建不含 iteration_id / parent_id 的 work_items，再打开
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "legacy.db"
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE work_items ("
            "id TEXT PRIMARY KEY, project_id TEXT NOT NULL, type TEXT NOT NULL, "
            "number INTEGER NOT NULL, title TEXT NOT NULL, "
            "description TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL DEFAULT '', "
            "status TEXT NOT NULL DEFAULT 'todo', priority TEXT NOT NULL DEFAULT 'medium', "
            "start_at TEXT NOT NULL DEFAULT '', end_at TEXT NOT NULL DEFAULT '', "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.commit()
        conn.close()
        store = Store(db)
        self.addCleanup(store.close)
        conn = sqlite3.connect(str(db))
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(work_items)")}
        finally:
            conn.close()
        self.assertIn("iteration_id", columns)
        self.assertIn("parent_id", columns)


class ItemLinkTestCase(unittest.TestCase):
    """P1-R03：父子层级与依赖关系、环拒绝。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "links.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")
        self.a = self.store.create_work_item(self.project.id, "A")
        self.b = self.store.create_work_item(self.project.id, "B")
        self.c = self.store.create_work_item(self.project.id, "C")

    def test_create_link_and_list(self):
        link = self.store.create_item_link(self.project.id, self.a.id, self.b.id, "blocks")
        self.assertEqual(link.relation_label, "阻塞")
        self.assertEqual(link.from_ref, "REQ-001")
        self.assertEqual(link.to_ref, "REQ-002")
        out = self.store.list_item_links(self.a.id)
        self.assertEqual([l.id for l in out["outgoing"]], [link.id])
        self.assertEqual(out["incoming"], [])
        inc = self.store.list_item_links(self.b.id)
        self.assertEqual([l.id for l in inc["incoming"]], [link.id])

    def test_cycle_is_rejected_with_refs(self):
        self.store.create_item_link(self.project.id, self.a.id, self.b.id, "blocks")
        self.store.create_item_link(self.project.id, self.b.id, self.c.id, "blocks")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_item_link(self.project.id, self.c.id, self.a.id, "blocks")
        self.assertIn("REQ-001", str(ctx.exception))
        self.assertIn("REQ-003", str(ctx.exception))

    def test_self_link_and_cross_project_rejected(self):
        with self.assertRaises(ValidationError):
            self.store.create_item_link(self.project.id, self.a.id, self.a.id, "blocks")
        other = self.store.create_project("另一个项目")
        foreign = self.store.create_work_item(other.id, "别项目")
        with self.assertRaises(ValidationError):
            self.store.create_item_link(self.project.id, self.a.id, foreign.id, "blocks")

    def test_parent_child_and_delete_parent_keeps_child(self):
        child = self.store.create_work_item(self.project.id, "子任务", parent_id=self.a.id)
        self.assertEqual(child.parent_id, self.a.id)
        # 父子环拒绝
        with self.assertRaises(ValidationError):
            self.store.update_work_item(self.a.id, parent_id=child.id)
        # 彻底删父 → 子保留、parent_id 清空
        self.store.purge_work_item(self.a.id)
        child = self.store.get_work_item(child.id)
        self.assertEqual(child.parent_id, "")

    def test_link_cascades_on_delete(self):
        self.store.create_item_link(self.project.id, self.a.id, self.b.id, "blocks")
        self.store.purge_work_item(self.a.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM item_links"), 0)


class ActivityTestCase(unittest.TestCase):
    """P1-R04：活动流只追加。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "activities.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")
        self.item = self.store.create_work_item(self.project.id, "用户登录", description="邮箱登录")

    def test_status_priority_and_body_changes_are_recorded(self):
        self.store.update_work_item(self.item.id, status="in_progress")
        self.store.update_work_item(self.item.id, priority="high", description="邮箱 + 手机登录")
        activities = self.store.list_activities(self.item.id)
        fields = [a.field for a in activities]
        self.assertIn("status", fields)
        self.assertIn("priority", fields)
        self.assertIn("description", fields)
        status = next(a for a in activities if a.field == "status")
        self.assertEqual((status.before, status.after), ("todo", "in_progress"))
        self.assertEqual(status.field_label, "状态")
        desc = next(a for a in activities if a.field == "description")
        self.assertEqual(desc.before, "邮箱登录")

    def test_no_change_no_record_and_append_only(self):
        self.store.update_work_item(self.item.id, title="用户登录")  # 同值
        self.assertEqual(self.store.list_activities(self.item.id), [])
        self.store.update_work_item(self.item.id, status="done")
        count = scalar(self.store.db_path, "SELECT COUNT(*) FROM activities")
        # 只读：没有 update / delete 方法
        self.assertFalse(hasattr(self.store, "update_activity"))
        self.assertFalse(hasattr(self.store, "delete_activity"))
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM activities"), count)

    def test_cascade_on_item_delete(self):
        self.store.update_work_item(self.item.id, status="done")
        self.store.purge_work_item(self.item.id)
        self.assertEqual(scalar(self.store.db_path, "SELECT COUNT(*) FROM activities"), 0)

    def test_snapshot_is_truncated(self):
        self.store.update_work_item(self.item.id, description="x" * 500)
        desc = next(a for a in self.store.list_activities(self.item.id) if a.field == "description")
        self.assertLessEqual(len(desc.after), 200)


class ProjectStatusTestCase(unittest.TestCase):
    """项目级工单状态配置：内置默认、自定义增删改、排序、与工单的联动。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db_path = self.tmp / "statuses.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("博客系统")
        self.other = self.store.create_project("另一个项目")

    def test_new_project_gets_four_builtin_statuses(self):
        statuses = self.store.list_project_statuses(self.project.id)
        self.assertEqual([s.key for s in statuses], ["todo", "in_progress", "done", "cancelled"])
        self.assertEqual([s.role for s in statuses], ["todo", "in_progress", "done", "cancelled"])
        self.assertEqual(
            [s.label for s in statuses],
            [DEFAULT_STATUS_LABELS[k] for k in ("todo", "in_progress", "done", "cancelled")],
        )
        self.assertTrue(all(s.builtin for s in statuses))
        self.assertEqual([s.position for s in statuses], [0, 1, 2, 3])
        # 两个项目各自一套，互不影响
        self.assertEqual(len(self.store.list_project_statuses(self.other.id)), 4)

    def test_custom_status_is_appended_and_validated(self):
        custom = self.store.create_project_status(self.project.id, "  待评审  ", "in_progress")
        self.assertTrue(custom.key.startswith("s"))
        self.assertFalse(custom.builtin)
        self.assertEqual((custom.label, custom.role, custom.position), ("待评审", "in_progress", 4))
        self.assertEqual(self.store.list_project_statuses(self.project.id)[-1].key, custom.key)

        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_status(self.project.id, "", "todo")
        self.assertEqual(ctx.exception.field, "label")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_status(self.project.id, "超长" * 7, "todo")
        self.assertEqual(ctx.exception.field, "label")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_project_status(self.project.id, "无类别", "unknown")
        self.assertEqual(ctx.exception.field, "role")

    def test_status_names_are_unique_per_project(self):
        with self.assertRaises(DuplicateNameError) as ctx:
            self.store.create_project_status(self.project.id, "待开始")
        self.assertEqual(ctx.exception.field, "label")
        # 另一个项目用自己的命名空间，同名不冲突
        self.store.create_project_status(self.other.id, "待评审")
        custom = self.store.create_project_status(self.project.id, "待评审")
        with self.assertRaises(DuplicateNameError):
            self.store.update_project_status(self.project.id, custom.key, label="已完成")
        renamed = self.store.update_project_status(self.project.id, custom.key, label="评审中")
        self.assertEqual(renamed.label, "评审中")

    def test_builtin_status_can_be_renamed_but_not_change_role(self):
        updated = self.store.update_project_status(self.project.id, "in_progress", label="处理中")
        self.assertEqual((updated.label, updated.role), ("处理中", "in_progress"))
        with self.assertRaises(ValidationError) as ctx:
            self.store.update_project_status(self.project.id, "in_progress", role="done")
        self.assertEqual(ctx.exception.field, "role")
        self.assertEqual(self.store.get_project_status(self.project.id, "in_progress").role, "in_progress")

    def test_delete_rules(self):
        with self.assertRaises(ValidationError) as ctx:
            self.store.delete_project_status(self.project.id, "todo")
        self.assertIn("内置", str(ctx.exception))
        custom = self.store.create_project_status(self.project.id, "待评审")
        item = self.store.create_work_item(self.project.id, "需要评审", status=custom.key)
        with self.assertRaises(ValidationError) as ctx:
            self.store.delete_project_status(self.project.id, custom.key)
        self.assertIn("1 条工单", str(ctx.exception))
        # 把工单改走后就可以删了
        self.store.update_work_item(item.id, status="done")
        self.store.delete_project_status(self.project.id, custom.key)
        self.assertEqual(len(self.store.list_project_statuses(self.project.id)), 4)

    def test_reorder_requires_exact_key_set(self):
        custom = self.store.create_project_status(self.project.id, "待评审")
        keys = [s.key for s in self.store.list_project_statuses(self.project.id)]
        reordered = self.store.reorder_project_statuses(
            self.project.id, [custom.key] + keys[:-1]
        )
        self.assertEqual(reordered[0].key, custom.key)
        self.assertEqual([s.position for s in reordered], [0, 1, 2, 3, 4])
        with self.assertRaises(ValidationError) as ctx:
            self.store.reorder_project_statuses(self.project.id, keys[:-1])
        self.assertEqual(ctx.exception.field, "keys")

    def test_items_use_configured_status_keys(self):
        custom = self.store.create_project_status(self.project.id, "待评审", "in_progress")
        item = self.store.create_work_item(self.project.id, "评审工单", status=custom.key)
        self.assertEqual(
            (item.status, item.status_label, item.status_role),
            (custom.key, "待评审", "in_progress"),
        )
        self.store.update_project_status(self.project.id, custom.key, label="评审中")
        self.assertEqual(self.store.list_work_items(self.project.id)[0].status_label, "评审中")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_work_item(self.project.id, "坏状态", status="ghost")
        self.assertEqual(ctx.exception.field, "status")
        with self.assertRaises(ValidationError) as ctx:
            self.store.update_work_item(item.id, status="ghost")
        self.assertEqual(ctx.exception.field, "status")

    def test_empty_status_defaults_to_first_todo_role(self):
        custom = self.store.create_project_status(self.project.id, "待评审", "todo")
        keys = [s.key for s in self.store.list_project_statuses(self.project.id)]
        self.store.reorder_project_statuses(self.project.id, [custom.key] + keys[:-1])
        item = self.store.create_work_item(self.project.id, "默认归属", status="")
        self.assertEqual(item.status, custom.key)

    def test_stats_and_filters_include_custom_statuses(self):
        custom = self.store.create_project_status(self.project.id, "待评审")
        self.store.create_work_item(self.project.id, "A", status=custom.key)
        stats = self.store.item_stats(self.project.id)
        self.assertEqual((stats[custom.key], stats["todo"]), (1, 0))
        filtered = self.store.list_work_items(self.project.id, status=custom.key)
        self.assertEqual([i.title for i in filtered], ["A"])

    def test_project_counts_follow_status_roles(self):
        custom = self.store.create_project_status(self.project.id, "已验收", "done")
        self.store.create_work_item(self.project.id, "完成项", status=custom.key)
        project = next(p for p in self.store.list_projects() if p.id == self.project.id)
        self.assertEqual((project.total, project.done, project.cancelled), (1, 1, 0))

    def test_deleting_project_removes_its_statuses(self):
        self.store.delete_project(self.project.id)
        self.assertEqual(
            scalar(
                self.db_path,
                "SELECT COUNT(*) FROM project_statuses WHERE project_id = ?",
                (self.project.id,),
            ),
            0,
        )


class ProjectStatusMigrationTestCase(unittest.TestCase):
    def test_existing_project_gets_default_statuses_without_overwriting(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "old.db"
        store = Store(db_path)
        project = store.create_project("旧项目")
        execute(db_path, "DELETE FROM project_statuses WHERE project_id = ?", (project.id,))
        store.close()

        reopened = Store(db_path)
        try:
            statuses = reopened.list_project_statuses(project.id)
            self.assertEqual(
                [s.key for s in statuses], ["todo", "in_progress", "done", "cancelled"]
            )
            self.assertTrue(all(s.builtin for s in statuses))
            reopened.update_project_status(project.id, "in_progress", label="处理中")
        finally:
            reopened.close()

        again = Store(db_path)
        self.addCleanup(again.close)
        statuses = again.list_project_statuses(project.id)
        self.assertEqual(statuses[1].label, "处理中")
        self.assertEqual(len(statuses), 4)


class ProjectPromptTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.store = Store(root / "t.db")
        self.addCleanup(self.store.close)
        self.dir = root / "proj"
        self.dir.mkdir()
        self.project = self.store.create_project("P", path=str(self.dir))

    def _file(self, name):
        return Path(self.dir) / ".pjm-harness" / "prompt-template" / f"{name}.md"

    def _template(self, name):
        return next(t for t in self.store.list_prompt_templates(self.project.id) if t["name"] == name)

    def test_builtins_seeded_on_create(self):
        names = {t["name"]: t["builtin"] for t in self.store.list_prompt_templates(self.project.id)}
        self.assertTrue(names.get("需求默认"))
        self.assertTrue(names.get("缺陷默认"))

    def test_save_writes_file_and_reads_from_file(self):
        self.store.save_prompt_template(self.project.id, "", "自定义", "模板 {{title}}")
        self.assertTrue(self._file("自定义").is_file())
        self.assertEqual(self._file("自定义").read_text(encoding="utf-8"), "模板 {{title}}")
        row = self._template("自定义")
        self.assertEqual(row["source"], "file")
        self.assertEqual(row["content"], "模板 {{title}}")

    def test_no_path_falls_back_to_db(self):
        project = self.store.create_project("NP")
        self.store.save_prompt_template(project.id, "", "只进库", "只进库 {{ref}}")
        row = next(t for t in self.store.list_prompt_templates(project.id) if t["name"] == "只进库")
        self.assertEqual(row["source"], "db")
        self.assertEqual(row["content"], "只进库 {{ref}}")

    def test_delete_removes_row_and_file(self):
        self.store.save_prompt_template(self.project.id, "", "待删", "x")
        self.assertTrue(self._file("待删").is_file())
        template = self._template("待删")
        self.store.delete_prompt_template(template["id"])
        self.assertFalse(self._file("待删").exists())
        self.assertNotIn("待删", [t["name"] for t in self.store.list_prompt_templates(self.project.id)])

    def test_builtin_cannot_be_deleted(self):
        builtin = next(t for t in self.store.list_prompt_templates(self.project.id) if t["builtin"])
        with self.assertRaises(ValidationError):
            self.store.delete_prompt_template(builtin["id"])

    def test_variables_rows_roundtrip(self):
        self.store.save_project_variables(
            self.project.id, [{"key": "greeting", "value": "你好", "remark": "问候"}]
        )
        self.assertEqual(self.store.get_project_variables(self.project.id), {"greeting": "你好"})
        rows = self.store.list_project_variables(self.project.id)
        self.assertEqual(rows, [{"key": "greeting", "value": "你好", "remark": "问候"}])

    def test_migrates_old_type_templates_into_builtins(self):
        db_path = Path(self._tmp.name) / "mig.db"
        first = Store(db_path)
        project = first.create_project("旧项目")
        first.close()
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            # 模拟旧库：没有内置提示词，旧「按类型模板」里存着需求内容
            conn.execute("DELETE FROM prompt_templates")
            conn.execute(
                "INSERT INTO project_prompts (project_id, type_key, content, updated_at) "
                "VALUES (?, 'requirement', '旧需求模板 {{ref}}', 't')",
                (project.id,),
            )
            conn.commit()
        finally:
            conn.close()
        reopened = Store(db_path)
        self.addCleanup(reopened.close)
        names = {t["name"]: t["content"] for t in reopened.list_prompt_templates(project.id)}
        self.assertEqual(names.get("需求默认"), "旧需求模板 {{ref}}")

    def test_migrates_old_variables_json_to_rows(self):
        db_path = Path(self._tmp.name) / "migv.db"
        first = Store(db_path)
        project = first.create_project("旧变量")
        first.close()
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DROP TABLE project_prompt_variables")
            conn.execute(
                "CREATE TABLE project_prompt_variables ("
                "project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE, "
                "variables TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL DEFAULT '')"
            )
            conn.execute(
                "INSERT INTO project_prompt_variables (project_id, variables, updated_at) "
                "VALUES (?, ?, 't')",
                (project.id, json.dumps({"greeting": "你好"})),
            )
            conn.commit()
        finally:
            conn.close()
        reopened = Store(db_path)
        self.addCleanup(reopened.close)
        rows = reopened.list_project_variables(project.id)
        self.assertEqual(rows, [{"key": "greeting", "value": "你好", "remark": ""}])


class AutomationTaskTestCase(StoreTestCase):
    """自动化任务定义与执行历史的存储层行为。"""

    def _task(self, project_id, **overrides):
        data = {
            "name": "每日同步",
            "type": "zentao_sync",
            "schedule_kind": "daily",
            "schedule_time": "09:30",
            "filter_zt_project": "12",
            "filter_zt_project_name": "禅道项目X",
        }
        data.update(overrides)
        return self.store.save_automation_task(project_id, data)

    def test_create_defaults_enabled_and_computes_next_run(self):
        project = self.store.create_project("A")
        task = self._task(project.id)
        self.assertEqual(task.enabled, 1)
        self.assertEqual(task.voice_notify, 0)  # 语音播报默认关闭
        self.assertTrue(task.next_run_at)  # 启用即算好下次触发时刻
        self.assertFalse(task.last_run_at)
        again = self.store.get_automation_task(task.id)
        self.assertEqual(again.name, "每日同步")

    def test_duplicate_name_in_same_project_rejected(self):
        project = self.store.create_project("A")
        self._task(project.id)
        with self.assertRaises(DuplicateNameError) as ctx:
            self._task(project.id, schedule_time="08:00")
        self.assertEqual(ctx.exception.field, "name")
        other = self.store.create_project("B")
        self._task(other.id)  # 不同项目可以同名

    def test_name_length_and_blank_rejected(self):
        project = self.store.create_project("A")
        with self.assertRaises(ValidationError):
            self._task(project.id, name="  ")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, name="x" * 51)
        self.assertEqual(ctx.exception.field, "name")

    def test_archived_project_rejected(self):
        project = self.store.create_project("A")
        self.store.update_project(project.id, status="archived")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id)
        self.assertEqual(ctx.exception.field, "project")

    def test_schedule_validation(self):
        project = self.store.create_project("A")
        for bad in ("9:30", "25:00", "ab:cd"):
            with self.assertRaises(ValidationError) as ctx:
                self._task(project.id, schedule_time=bad)
            self.assertEqual(ctx.exception.field, "schedule")
        for bad in (0, 24, "x"):
            with self.assertRaises(ValidationError) as ctx:
                self._task(project.id, schedule_kind="interval", interval_hours=bad)
            self.assertEqual(ctx.exception.field, "schedule")
        ok = self._task(project.id, schedule_kind="interval", interval_hours=6)
        self.assertEqual(ok.interval_hours, 6)
        self.assertEqual(ok.schedule_time, "")

    def test_window_fields_must_be_paired(self):
        project = self.store.create_project("A")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, window_days=3)
        self.assertEqual(ctx.exception.field, "window_date_field")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, window_date_field="est_started")
        self.assertEqual(ctx.exception.field, "window_days")
        with self.assertRaises(ValidationError):
            self._task(project.id, window_date_field="est_started", window_days=366)
        ok = self._task(project.id, window_date_field="deadline", window_days=7)
        self.assertEqual((ok.window_date_field, ok.window_days), ("deadline", 7))

    def test_zentao_sync_requires_zt_project(self):
        project = self.store.create_project("A")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, filter_zt_project="")
        self.assertEqual(ctx.exception.field, "filter_zt_project")

    def test_voice_notify_validation_and_roundtrip(self):
        project = self.store.create_project("A")
        task = self._task(project.id, voice_notify=1)
        self.assertEqual(task.voice_notify, 1)
        listed = self.store.list_automation_tasks(project.id)
        self.assertEqual(listed[0].voice_notify, 1)  # list 原样带回
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, name="B", voice_notify=2)
        self.assertEqual(ctx.exception.field, "voice_notify")
        # 修改开关只影响该任务，且 updated_at 随之更新
        updated = self.store.save_automation_task(project.id, {
            "id": task.id, "name": task.name, "type": "zentao_sync",
            "schedule_kind": "daily", "schedule_time": "09:30",
            "filter_zt_project": "12", "voice_notify": True,
        })
        self.assertEqual(updated.voice_notify, 1)
        self.assertGreaterEqual(updated.updated_at, task.updated_at)
        other = self.store.get_automation_task(
            self._task(project.id, name="C").id)
        self.assertEqual(other.voice_notify, 0)

    def test_update_unknown_type_rejected(self):
        project = self.store.create_project("A")
        with self.assertRaises(ValidationError) as ctx:
            self._task(project.id, target_type="nope")
        self.assertEqual(ctx.exception.field, "type")

    def test_enable_disable_toggles_next_run(self):
        project = self.store.create_project("A")
        task = self._task(project.id)
        disabled = self.store.set_automation_task_enabled(task.id, False)
        self.assertEqual(disabled.enabled, 0)
        self.assertEqual(disabled.next_run_at, "")
        enabled = self.store.set_automation_task_enabled(task.id, True)
        self.assertEqual(enabled.enabled, 1)
        self.assertTrue(enabled.next_run_at)

    def test_delete_keeps_runs_items_and_links(self):
        project = self.store.create_project("A")
        task = self._task(project.id)
        run = self.store.create_automation_run(task.id, project.id, task.name, "manual")
        self.store.finish_automation_run(run.id, "success", {"created": 1})
        item = self.store.create_work_item(project.id, "同步来的", source={
            "zt_project_id": "12", "zt_project_name": "X",
            "object_type": "story", "object_id": "100", "object_title": "t",
        })
        self.store.delete_automation_task(task.id)
        with self.assertRaises(NotFoundError):
            self.store.get_automation_task(task.id)
        runs = self.store.list_automation_runs(task.id)  # 任务删除后历史仍可读
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].task_name, "每日同步")  # 快照保留任务名
        self.assertEqual(self.store.get_work_item(item.id).title, "同步来的")
        self.assertIsNotNone(self.store.zentao_link(item.id))

    def test_project_delete_cascades(self):
        project = self.store.create_project("A")
        task = self._task(project.id)
        self.store.create_automation_run(task.id, project.id, task.name, "schedule")
        self.store.delete_project(project.id)
        self.assertEqual(scalar(
            self.db_path, "SELECT COUNT(*) FROM automation_runs WHERE project_id = ?",
            (project.id,)), 0)


class AutomationRunTestCase(StoreTestCase):
    def _task(self, project):
        return self.store.save_automation_task(project.id, {
            "name": "T", "type": "zentao_sync", "schedule_kind": "daily",
            "schedule_time": "09:30", "filter_zt_project": "12",
        })

    def test_run_lifecycle_and_counts(self):
        project = self.store.create_project("A")
        task = self._task(project)
        run = self.store.create_automation_run(task.id, project.id, task.name, "manual")
        self.assertEqual(run.status, "running")
        self.assertEqual(run.finished_at, "")
        finished = self.store.finish_automation_run(
            run.id, "partial",
            {"created": 1, "updated": 2, "failed": 1, "skipped": 4, "duplicate": 3},
            "部分失败", '[{"kind": "duplicate", "ref": "REQ-001"}]')
        self.assertEqual(finished.status, "partial")
        self.assertEqual(
            (finished.created_count, finished.updated_count, finished.failed_count,
             finished.skipped_count, finished.duplicate_count), (1, 2, 1, 4, 3))
        self.assertIn("REQ-001", finished.detail)
        self.assertTrue(finished.finished_at)
        with self.assertRaises(ValidationError):
            self.store.finish_automation_run(run.id, "running")

    def test_runs_ordered_desc_with_limit(self):
        project = self.store.create_project("A")
        task = self._task(project)
        for index in range(5):
            run = self.store.create_automation_run(
                task.id, project.id, task.name, "schedule",
                started_at=f"2026-12-2{index} 10:00:00")
            self.store.finish_automation_run(
                run.id, "success", finished_at=f"2026-12-2{index} 10:01:00")
        runs = self.store.list_automation_runs(task.id, limit=3)
        self.assertEqual(len(runs), 3)
        self.assertEqual(runs[0].started_at, "2026-12-24 10:00:00")

    def test_skip_record_is_terminal_with_zero_counts(self):
        project = self.store.create_project("A")
        task = self._task(project)
        skip = self.store.record_automation_skip(task, "2026-12-25 10:00:00", "上次未结束")
        self.assertEqual(skip.status, "skipped")
        self.assertEqual(skip.trigger_kind, "schedule")
        self.assertEqual(skip.started_at, skip.finished_at)
        self.assertEqual(
            (skip.created_count, skip.updated_count, skip.failed_count,
             skip.skipped_count, skip.duplicate_count), (0, 0, 0, 0, 0))

    def test_interrupt_running_marks_stopped(self):
        project = self.store.create_project("A")
        task = self._task(project)
        self.store.create_automation_run(task.id, project.id, task.name, "schedule")
        done = self.store.create_automation_run(task.id, project.id, task.name, "manual")
        self.store.finish_automation_run(done.id, "success")
        self.assertEqual(self.store.interrupt_running_automation_runs(), 1)
        statuses = [r.status for r in self.store.list_automation_runs(task.id)]
        self.assertEqual(sorted(statuses), ["stopped", "success"])
        stopped = [r for r in self.store.list_automation_runs(task.id)
                   if r.status == "stopped"][0]
        self.assertIn("应用退出", stopped.message)
        self.assertTrue(stopped.finished_at)


class ZentaoLinkLookupTestCase(StoreTestCase):
    """规则 A：按三元组的全库反查。"""

    def _linked_item(self, project, object_id="100"):
        return self.store.create_work_item(project.id, f"工单{object_id}", source={
            "zt_project_id": "12", "zt_project_name": "X",
            "object_type": "story", "object_id": object_id, "object_title": "t",
        })

    def test_find_hit_in_other_project_brings_name_and_ref(self):
        project_a = self.store.create_project("项目A")
        project_b = self.store.create_project("项目B")
        item = self._linked_item(project_b)
        hit = self.store.find_zentao_link("12", "story", "100")
        self.assertEqual(hit["item_id"], item.id)
        self.assertEqual(hit["project_id"], project_b.id)
        self.assertEqual(hit["project_name"], "项目B")
        self.assertEqual(hit["item_ref"], "REQ-001")
        self.assertEqual(hit["item_title"], "工单100")

    def test_find_miss_and_soft_deleted(self):
        project = self.store.create_project("项目A")
        self.assertIsNone(self.store.find_zentao_link("12", "story", "999"))
        item = self._linked_item(project)
        self.assertIsNotNone(self.store.find_zentao_link("12", "story", "100"))
        self.store.delete_work_item(item.id)  # 进回收站的对象允许重新同步
        self.assertIsNone(self.store.find_zentao_link("12", "story", "100"))


class AutomationRuleBLookupTestCase(StoreTestCase):
    def _task(self, project, name, zt_project="12", enabled=True):
        task = self.store.save_automation_task(project.id, {
            "name": name, "type": "zentao_sync", "schedule_kind": "daily",
            "schedule_time": "09:30", "filter_zt_project": zt_project,
        })
        if not enabled:
            self.store.set_automation_task_enabled(task.id, False)
        return task

    def test_finds_enabled_task_in_other_project(self):
        project_a = self.store.create_project("项目A")
        project_b = self.store.create_project("项目B")
        task_a = self._task(project_a, "A的同步")
        task_b = self._task(project_b, "B的同步")
        hits = self.store.find_enabled_tasks_by_zt_project(
            "12", exclude_task_id=task_b.id, exclude_project_id=project_b.id)
        self.assertEqual([(h["project_name"], h["task_name"]) for h in hits],
                         [("项目A", "A的同步")])

    def test_same_project_and_disabled_are_excluded(self):
        project_a = self.store.create_project("项目A")
        project_b = self.store.create_project("项目B")
        self._task(project_a, "A1")
        self._task(project_a, "A2")  # 同项目引用：合法，不触发
        task_b = self._task(project_b, "B的同步", enabled=False)  # 停用不触发
        hits = self.store.find_enabled_tasks_by_zt_project(
            "12", exclude_task_id="", exclude_project_id=project_a.id)
        self.assertEqual(hits, [])  # A1/A2 同项目被排除，B 停用被排除
        hits = self.store.find_enabled_tasks_by_zt_project(
            "12", exclude_task_id=task_b.id, exclude_project_id=project_b.id)
        # A1/A2 相对项目B都是「其他项目」的启用中任务，都命中
        self.assertEqual(sorted(h["task_name"] for h in hits), ["A1", "A2"])


class AutomationMigrationTestCase(unittest.TestCase):
    """开发期旧库：已建过无 voice_notify 列的 automation_tasks，打开时自动补列。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_voice_notify_column_added_to_legacy_dev_db(self):
        db_path = Path(self._tmp.name) / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "CREATE TABLE automation_tasks ("
                "id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL, "
                "type TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, "
                "schedule_kind TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO automation_tasks (id, project_id, name, type, schedule_kind, "
                "created_at, updated_at) VALUES ('t1', 'p1', '旧任务', 'zentao_sync', 'daily', 'x', 'x')"
            )
            conn.commit()
        finally:
            conn.close()
        store = Store(db_path)  # _SCHEMA IF NOT EXISTS 不覆盖旧表，由迁移补列
        self.addCleanup(store.close)
        columns = {row["name"] for row in
                   store._conn.execute("PRAGMA table_info(automation_tasks)")}
        self.assertIn("voice_notify", columns)
        self.assertEqual(store._conn.execute(
            "SELECT voice_notify FROM automation_tasks WHERE id = 't1'").fetchone()[0], 0)


class CanvasBaseCase(unittest.TestCase):
    """画布测试的公共夹具：一个项目和它的（唯一）文件夹。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.db_path = root / "t.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.dir = root / "proj"
        self.dir.mkdir()
        self.other = root / "other"
        self.other.mkdir()
        self.project = self.store.create_project("P", path=str(self.dir))
        self.store.set_project_paths(self.project.id, [str(self.dir)])

    def _create(self, name="方案梳理", path=""):
        return self.store.create_canvas(self.project.id, name, path)

    def _file(self, row):
        return Path(row["storage_path"]) / ".pjm-harness" / "canvas" / row["filename"]


class CanvasStoreTestCase(CanvasBaseCase):
    """画布索引与文件：建 / 列 / 改名 / 重新指定文件夹 / 删除，以及文件状态判定。"""

    def test_canvases_table_is_created(self):
        self.assertIn("canvases", table_names(self.db_path))

    def test_create_writes_file_and_index(self):
        row = self._create("方案 梳理")
        self.assertEqual(row["name"], "方案 梳理")
        self.assertEqual(row["filename"], "方案_梳理.json")
        self.assertFalse(row["missing"])
        self.assertFalse(row["folder_removed"])
        path = self._file(row)
        self.assertTrue(path.is_file())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"version": 1, "nodes": [], "edges": [],
                          "view": {"zoom": 1.0, "pan_x": 0.0, "pan_y": 0.0}})
        self.assertEqual([item["name"] for item in self.store.list_canvases(self.project.id)], ["方案 梳理"])

    def test_duplicate_name_casefold(self):
        self._create("方案")
        with self.assertRaises(DuplicateNameError):
            self._create("方案")
        project2 = self.store.create_project("P2", path=str(self.other))
        self.store.set_project_paths(project2.id, [str(self.other)])
        self.store.create_canvas(project2.id, "Plan")
        with self.assertRaises(DuplicateNameError):
            self.store.create_canvas(project2.id, "plan")

    def test_name_validation(self):
        with self.assertRaises(ValidationError):
            self._create("x" * 31)

    def test_default_name_when_blank(self):
        first = self._create("")
        self.assertEqual(first["name"], "默认画布")
        second = self._create("   ")
        self.assertEqual(second["name"], "默认画布 2")
        third = self.store.create_canvas(self.project.id)
        self.assertEqual(third["name"], "默认画布 3")

    def test_requires_project_folder(self):
        bare = self.store.create_project("Bare")
        with self.assertRaises(ValidationError) as ctx:
            self.store.create_canvas(bare.id, "画布")
        self.assertEqual(ctx.exception.field, "storage_path")

    def test_storage_path_must_belong_to_project(self):
        with self.assertRaises(ValidationError) as ctx:
            self._create("画布", str(self.other))
        self.assertEqual(ctx.exception.field, "storage_path")
        row = self._create("命中", str(self.dir))
        self.assertEqual(row["storage_path"], str(self.dir))

    def test_second_folder_is_used_when_chosen(self):
        self.store.set_project_paths(self.project.id, [str(self.dir), str(self.other)])
        row = self._create("副盘画布", str(self.other))
        self.assertEqual(row["storage_path"], str(self.other))
        self.assertTrue(self._file(row).is_file())

    def test_canvas_limit(self):
        for index in range(20):
            self._create("画布%d" % index)
        with self.assertRaises(CanvasLimitError):
            self._create("第21张")

    def test_filename_collision_between_projects_sharing_folder(self):
        project2 = self.store.create_project("P2", path=str(self.dir))
        self.store.set_project_paths(project2.id, [str(self.dir)])
        first = self._create("同名")
        second = self.store.create_canvas(project2.id, "同名")
        self.assertNotEqual(first["filename"], second["filename"])
        self.assertTrue(second["filename"].startswith("同名_"))
        self.assertEqual(json.loads(self._file(first).read_text(encoding="utf-8"))["version"], 1)

    def test_file_on_disk_blocks_overwrite(self):
        target = self.dir / ".pjm-harness" / "canvas" / "占用.json"
        target.parent.mkdir(parents=True)
        target.write_text("{}", encoding="utf-8")
        row = self._create("占用")
        self.assertNotEqual(row["filename"], "占用.json")
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_create_failure_leaves_no_index(self):
        with mock.patch("builtins.open", side_effect=OSError("denied")):
            with self.assertRaises(CanvasError) as ctx:
                self._create("写不出")
        self.assertEqual(ctx.exception.kind, "io")
        self.assertEqual(self.store.list_canvases(self.project.id), [])

    def test_rename_updates_name_and_file(self):
        row = self._create("旧名")
        old_path = self._file(row)
        result = self.store.rename_canvas(row["id"], "新名")
        self.assertEqual(result["canvas"]["name"], "新名")
        self.assertEqual(result["canvas"]["filename"], "新名.json")
        self.assertEqual(result["file_error"], "")
        self.assertFalse(old_path.exists())
        self.assertTrue((old_path.parent / "新名.json").is_file())

    def test_rename_to_same_name_is_noop(self):
        row = self._create("同名")
        result = self.store.rename_canvas(row["id"], "同名")
        self.assertEqual(result["file_error"], "")
        self.assertEqual(self.store.list_canvases(self.project.id)[0]["updated_at"], row["updated_at"])

    def test_rename_file_failure_keeps_old_filename(self):
        row = self._create("旧名")
        with mock.patch("project_harness.storage.os.replace", side_effect=OSError("busy")):
            result = self.store.rename_canvas(row["id"], "新名")
        self.assertEqual(result["canvas"]["name"], "新名")
        self.assertEqual(result["canvas"]["filename"], "旧名.json")
        self.assertIn("改名失败", result["file_error"])
        self.assertTrue(self._file(result["canvas"]).is_file())

    def test_rename_missing_canvas_keeps_filename(self):
        row = self._create("缺失")
        self._file(row).rename(self._file(row).with_name("moved.bak"))
        result = self.store.rename_canvas(row["id"], "改了名")
        self.assertEqual(result["file_error"], "")
        self.assertEqual(result["canvas"]["filename"], row["filename"])
        self.assertTrue(result["canvas"]["missing"])

    def test_delete_removes_file_and_row(self):
        row = self._create("待删")
        path = self._file(row)
        result = self.store.delete_canvas(row["id"])
        self.assertEqual(result, {"deleted": True, "file_removed": True, "path": str(path)})
        self.assertFalse(path.exists())
        self.assertEqual(self.store.list_canvases(self.project.id), [])

    def test_delete_keeps_index_when_file_is_a_directory(self):
        row = self._create("占用中")
        path = self._file(row)
        path.rename(path.with_name("backup.bin"))
        path.mkdir()  # 同名目录占住路径：文件删除会失败
        result = self.store.delete_canvas(row["id"])
        self.assertFalse(result["file_removed"])
        self.assertEqual(self.store.list_canvases(self.project.id), [])

    def test_delete_project_cascades_index_but_keeps_file(self):
        row = self._create("随项目")
        path = self._file(row)
        self.store.delete_project(self.project.id)
        self.assertTrue(path.is_file())
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM canvases").fetchone()[0], 0)

    def test_read_status_missing_keeps_content(self):
        row = self._create("缺失")
        path = self._file(row)
        original = path.read_text(encoding="utf-8")
        path.rename(path.with_name("gone.bak"))
        result = self.store.read_canvas_doc(row["id"])
        self.assertEqual(result["status"], "missing")
        self.assertTrue(self.store.list_canvases(self.project.id)[0]["missing"])
        self.assertEqual(path.with_name("gone.bak").read_text(encoding="utf-8"), original)

    def test_read_status_corrupt(self):
        row = self._create("损坏")
        path = self._file(row)
        path.write_text("{oops", encoding="utf-8")
        result = self.store.read_canvas_doc(row["id"])
        self.assertEqual(result["status"], "corrupt")
        self.assertEqual(path.read_text(encoding="utf-8"), "{oops")

    def test_folder_removed_state_and_relocation(self):
        row = self._create("搬家")
        path = self._file(row)
        self.store.set_project_paths(self.project.id, [str(self.other)])
        listed = self.store.list_canvases(self.project.id)[0]
        self.assertTrue(listed["missing"])
        self.assertTrue(listed["folder_removed"])
        result = self.store.read_canvas_doc(row["id"])
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["reason"], "folder_removed")
        target = self.other / ".pjm-harness" / "canvas" / row["filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        self.store.set_project_paths(self.project.id, [str(self.other), str(self.dir)])
        relocated = self.store.relocate_canvas(row["id"], str(self.other))
        self.assertEqual(relocated["storage_path"], str(self.other))
        self.assertFalse(relocated["missing"])
        self.assertFalse(relocated["folder_removed"])

    def test_relocate_validation(self):
        row = self._create("搬家")
        self.store.set_project_paths(self.project.id, [str(self.dir), str(self.other)])
        with self.assertRaises(ValidationError):
            self.store.relocate_canvas(row["id"], str(self.other))
        with self.assertRaises(ValidationError) as ctx:
            self.store.relocate_canvas(row["id"], str(self._tmp.name))
        self.assertEqual(ctx.exception.field, "storage_path")
        with self.assertRaises(ValidationError):
            self.store.relocate_canvas(row["id"], "")

    def test_relocate_rejects_occupied_file(self):
        first = self._create("第一张")
        second = self._create("第二张")
        self.store._conn.execute(
            "UPDATE canvases SET filename = ? WHERE id = ?", (first["filename"], second["id"])
        )
        with self.assertRaises(ValidationError) as ctx:
            self.store.relocate_canvas(first["id"], str(self.dir))
        self.assertIn("占用", str(ctx.exception))

    def test_write_skips_unchanged_and_leaves_no_tmp(self):
        row = self._create("写入")
        doc = self.store.read_canvas_doc(row["id"])["doc"]
        self.assertFalse(self.store.write_canvas_doc(row["id"], doc))
        doc["nodes"].append({
            "id": "n_x", "kind": "sticky", "ref_id": "", "text": "", "color": "default",
            "x": 1.0, "y": 2.0, "created_at": "", "updated_at": "",
        })
        self.assertTrue(self.store.write_canvas_doc(row["id"], doc))
        self.assertEqual(list(self._file(row).parent.glob("*.tmp")), [])
        self.assertEqual(len(json.loads(self._file(row).read_text(encoding="utf-8"))["nodes"]), 1)

    def test_write_failure_raises_io_and_keeps_old_content(self):
        row = self._create("写入失败")
        path = self._file(row)
        original = path.read_text(encoding="utf-8")
        doc = self.store.read_canvas_doc(row["id"])["doc"]
        doc["nodes"].append({"id": "n_x", "kind": "sticky", "ref_id": "", "text": "",
                             "color": "default", "x": 0.0, "y": 0.0,
                             "created_at": "", "updated_at": ""})
        with mock.patch("project_harness.storage.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(CanvasError) as ctx:
                self.store.write_canvas_doc(row["id"], doc)
        self.assertEqual(ctx.exception.kind, "io")
        self.assertEqual(path.read_text(encoding="utf-8"), original)


class CanvasContentTestCase(CanvasBaseCase):
    """画布内容方法：节点 / 连线 / 视图 / 摘要。"""

    def setUp(self):
        super().setUp()
        self.canvas_row = self._create("内容")
        self.item = self.store.create_work_item(self.project.id, "第一件事")
        self.case = self.store.create_test_case(self.project.id, "登录用例")
        (self.dir / "a.png").write_bytes(b"png")
        self.file_row = self.store.create_project_file(
            self.project.id, str(self.dir / "a.png"), "设计稿/a.png"
        )

    def _nodes(self):
        return self.store.read_canvas_doc(self.canvas_row["id"])["doc"]["nodes"]

    def _edges(self):
        return self.store.read_canvas_doc(self.canvas_row["id"])["doc"]["edges"]

    def test_add_nodes_of_each_kind(self):
        item_node = self.store.add_canvas_node(self.canvas_row["id"], "item", ref_id=self.item.id, x=1, y=2)
        sticky = self.store.add_canvas_node(self.canvas_row["id"], "sticky", text="记一笔")
        self.assertEqual(item_node["kind"], "item")
        self.assertEqual(sticky["text"], "记一笔")
        self.assertEqual(len(self._nodes()), 2)

    def test_reference_must_belong_to_project(self):
        other_project = self.store.create_project("别的", path=str(self.other))
        self.store.set_project_paths(other_project.id, [str(self.other)])
        foreign = self.store.create_work_item(other_project.id, "别人家的工单")
        with self.assertRaises(ValidationError) as ctx:
            self.store.add_canvas_node(self.canvas_row["id"], "item", ref_id=foreign.id)
        self.assertEqual(ctx.exception.field, "ref_id")

    def test_soft_deleted_item_is_rejected(self):
        self.store.delete_work_item(self.item.id)
        with self.assertRaises(ValidationError):
            self.store.add_canvas_node(self.canvas_row["id"], "item", ref_id=self.item.id)

    def test_missing_ref_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.store.add_canvas_node(self.canvas_row["id"], "case", ref_id="nope")

    def test_update_and_delete_node_cascade(self):
        left = self.store.add_canvas_node(self.canvas_row["id"], "sticky", text="左")
        right = self.store.add_canvas_node(self.canvas_row["id"], "sticky", text="右")
        self.store.add_canvas_edge(self.canvas_row["id"], left["id"], right["id"])
        moved = self.store.update_canvas_node(self.canvas_row["id"], left["id"], {"x": 9, "y": 8})
        self.assertEqual((moved["x"], moved["y"]), (9.0, 8.0))
        result = self.store.delete_canvas_node(self.canvas_row["id"], right["id"])
        self.assertEqual(result["edges_removed"], 1)
        self.assertEqual([node["id"] for node in self._nodes()], [left["id"]])
        self.assertEqual(self._edges(), [])

    def test_edge_cycle_rejected(self):
        a = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        b = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        c = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        self.store.add_canvas_edge(self.canvas_row["id"], a["id"], b["id"])
        self.store.add_canvas_edge(self.canvas_row["id"], b["id"], c["id"])
        with self.assertRaises(CanvasCycleError):
            self.store.add_canvas_edge(self.canvas_row["id"], c["id"], a["id"])

    def test_self_and_duplicate_edges_rejected(self):
        a = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        b = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        self.store.add_canvas_edge(self.canvas_row["id"], a["id"], b["id"])
        with self.assertRaises(CanvasError) as ctx:
            self.store.add_canvas_edge(self.canvas_row["id"], a["id"], b["id"])
        self.assertEqual(ctx.exception.kind, "validation")
        with self.assertRaises(CanvasError) as ctx:
            self.store.add_canvas_edge(self.canvas_row["id"], a["id"], a["id"])
        self.assertEqual(ctx.exception.kind, "validation")

    def test_edge_label_is_saved_and_cleared(self):
        a = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        b = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        edge = self.store.add_canvas_edge(self.canvas_row["id"], a["id"], b["id"])
        self.assertEqual(edge["label"], "")
        labelled = self.store.set_canvas_edge_label(self.canvas_row["id"], edge["id"], "先做这个")
        self.assertEqual(labelled["label"], "先做这个")
        stored = self.store.read_canvas_doc(self.canvas_row["id"])["doc"]["edges"][0]
        self.assertEqual(stored["label"], "先做这个")
        cleared = self.store.set_canvas_edge_label(self.canvas_row["id"], edge["id"], "")
        self.assertEqual(cleared["label"], "")
        with self.assertRaises(CanvasError) as ctx:
            self.store.set_canvas_edge_label(self.canvas_row["id"], edge["id"], "x" * 31)
        self.assertEqual(ctx.exception.field, "label")

    def test_delete_edge_keeps_nodes(self):
        a = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        b = self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        edge = self.store.add_canvas_edge(self.canvas_row["id"], a["id"], b["id"])
        self.assertEqual(self.store.delete_canvas_edge(self.canvas_row["id"], edge["id"]),
                         {"deleted": True})
        self.assertEqual(len(self._nodes()), 2)
        self.assertEqual(self._edges(), [])

    def test_editing_missing_or_corrupt_canvas_is_rejected(self):
        path = self._file(self.canvas_row)
        path.rename(path.with_name("gone.bak"))
        with self.assertRaises(CanvasError) as ctx:
            self.store.add_canvas_node(self.canvas_row["id"], "sticky")
        self.assertEqual(ctx.exception.kind, "missing")
        path.write_text("{oops", encoding="utf-8")
        with self.assertRaises(CanvasError) as ctx:
            self.store.save_canvas_view(self.canvas_row["id"], 1.0, 0.0, 0.0)
        self.assertEqual(ctx.exception.kind, "corrupt")

    def test_view_is_saved_without_touching_updated_at(self):
        before = self.store.list_canvases(self.project.id)[0]["updated_at"]
        self.assertEqual(self.store.save_canvas_view(self.canvas_row["id"], 0.5, -3, 4), {"saved": True})
        self.assertEqual(self.store.read_canvas_doc(self.canvas_row["id"])["doc"]["view"],
                         {"zoom": 0.5, "pan_x": -3.0, "pan_y": 4.0})
        self.assertEqual(self.store.list_canvases(self.project.id)[0]["updated_at"], before)

    def test_summaries_reflect_source_and_deletion(self):
        result = self.store.canvas_ref_summaries(
            self.project.id, {"item": [self.item.id], "case": [self.case.id], "file": [self.file_row.id]})
        self.assertEqual(result["item"][self.item.id]["summary"], "REQ-001 第一件事")
        self.assertEqual(result["case"][self.case.id]["summary"], "TC-001 登录用例")
        self.assertEqual(result["file"][self.file_row.id]["summary"], "a.png")
        self.assertFalse(result["item"][self.item.id]["deleted"])
        requirement = next(t for t in self.store.list_item_types() if t.key == "requirement")
        self.assertEqual(result["item"][self.item.id]["color"], requirement.color)
        self.store.update_item_type("requirement", color="#db2777")
        recolored = self.store.canvas_ref_summaries(self.project.id, {"item": [self.item.id]})
        self.assertEqual(recolored["item"][self.item.id]["color"], "#db2777")
        self.store.update_work_item(self.item.id, title="改过的标题")
        again = self.store.canvas_ref_summaries(self.project.id, {"item": [self.item.id]})
        self.assertEqual(again["item"][self.item.id]["title"], "改过的标题")
        self.store.delete_work_item(self.item.id)
        soft = self.store.canvas_ref_summaries(self.project.id, {"item": [self.item.id]})
        self.assertTrue(soft["item"][self.item.id]["deleted"])
        self.assertEqual(soft["item"][self.item.id]["summary"], "REQ-001 改过的标题")
        self.store.delete_test_case(self.case.id)
        gone = self.store.canvas_ref_summaries(self.project.id, {"case": [self.case.id]})
        self.assertEqual(gone["case"], {})
        self.assertEqual(self.store.canvas_ref_summaries(self.project.id, {}),
                         {"item": {}, "case": {}, "file": {}})


if __name__ == "__main__":
    unittest.main()
