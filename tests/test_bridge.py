#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bridge.Api 的单元测试：前端能调用的每个方法都返回约定的字典结构。"""
import base64
import inspect
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from project_harness import __version__, bridge, export
from project_harness.bridge import Api
from project_harness.storage import Store

PUBLIC_METHODS = {
    "app_info", "list_projects", "projects_overview", "list_project_paths", "list_work_items", "build_prompt", "export_work_item",
    "preview_item_prompt",
    "get_project_variables", "save_project_variables", "save_project_prompt_path",
    "list_prompt_templates", "save_prompt_template", "delete_prompt_template", "set_item_prompt_template",
    "list_global_prompts", "save_global_prompt",
    "export_project", "save_project", "delete_project", "save_work_item",
    "set_work_item_status", "delete_work_item", "list_deleted_work_items",
    "restore_work_item", "purge_work_item", "list_item_types", "save_item_type",
    "delete_item_type", "pick_folder", "pick_files", "pick_material_folder", "save_text",
    "list_project_statuses", "save_project_status", "delete_project_status",
    "reorder_project_statuses",
    "open_folder", "get_settings", "save_setting",
    "list_test_cases", "save_test_case", "delete_test_case", "export_test_cases",
    "list_test_plans", "save_test_plan", "delete_test_plan", "set_plan_cases",
    "list_test_runs", "set_test_run", "create_bug_from_run", "export_test_plan",
    "list_project_files", "save_project_files", "save_project_file",
    "update_project_file", "relocate_project_file", "delete_project_file",
    "open_project_file", "open_project_file_folder",
    "save_project_folder", "delete_project_folder",
    "list_work_item_cases", "list_case_work_items", "link_work_item_case",
    "unlink_work_item_case", "list_item_files", "attach_item_files", "detach_item_file",
    "get_item_verification", "save_item_verification",
    "verify_item", "build_handoff", "list_item_runs", "check_item_gate",
    "save_iteration", "list_iterations", "delete_iteration",
    "list_item_links", "save_item_link", "delete_item_link", "list_activities",
    "scan_code_tests", "run_code_tests", "detect_runners", "check_environment",
    "list_coding_tools", "coding_prompt", "start_vibe_coding",
    "start_coding_task", "list_coding_tasks", "get_coding_task_log",
    "write_coding_task", "resize_coding_task", "minimize_coding_task",
    "attach_coding_task", "cancel_coding_task", "delete_coding_task",
    "start_terminal", "read_terminal", "write_terminal", "resize_terminal", "close_terminal",
    "todoist_status", "todoist_projects", "push_to_todoist",
    "zentao_status", "zentao_save_config", "zentao_clear_config", "zentao_projects",
    "zentao_stories", "zentao_tests", "zentao_object_detail", "zentao_create_item",
    "zentao_item_source",
    "list_automation_tasks", "save_automation_task", "delete_automation_task",
    "set_automation_task_enabled", "run_automation_task", "stop_automation_run",
    "list_automation_runs", "automation_status",
    "list_canvases", "create_canvas", "rename_canvas", "relocate_canvas", "delete_canvas",
    "open_canvas", "add_canvas_node", "update_canvas_node", "delete_canvas_node",
    "add_canvas_edge", "delete_canvas_edge", "set_canvas_edge_label", "save_canvas_view",
    "autodraw_canvas",
    "export_canvas", "save_bytes",
    "get_spec_phases", "save_spec_phase", "approve_spec_phase", "set_work_item_spec_phase",
}


def settings_rows(store):
    """绕过 Store 直接读数据库文件，确认设置真的在 SQLite 里。"""
    conn = sqlite3.connect(store.db_path)
    try:
        return dict(conn.execute("SELECT key, value FROM settings"))
    finally:
        conn.close()


def scalar(db_path, sql, params=()):
    """绕过 Store 直接查数据库文件里的一个标量。"""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


class FakeDialogs:
    """代替 pywebview 的原生文件对话框。"""

    def __init__(self):
        self.saved = []
        self.saved_bytes = []
        self.picked_initial = None
        self.folder = None
        self.files = []
        self.fail_with = None

    def pick_folder(self, initial=""):
        self.picked_initial = initial
        return self.folder

    def pick_files(self, initial=""):
        self.picked_initial = initial
        return list(self.files)

    def save_text(self, filename, content):
        if self.fail_with:
            raise self.fail_with
        self.saved.append((filename, content))
        return f"C:/out/{filename}"

    def save_bytes(self, filename, data, file_types):
        if self.fail_with:
            raise self.fail_with
        self.saved_bytes.append((filename, data, file_types))
        return f"C:/out/{filename}"


class ProjectPathApiTestCase(unittest.TestCase):
    """多文件夹路径：保存/读取、选择校验，以及需要目录的操作按所选路径执行。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "paths.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="window")
        self.project = self.store.create_project(
            "多目录", paths=[str(self.tmp / "a"), str(self.tmp / "b")]
        )
        self.item = self.store.create_work_item(self.project.id, "用户登录")

    def test_save_project_with_multiple_paths(self):
        result = self.api.save_project({
            "id": self.project.id, "name": "多目录", "status": "active",
            "description": "", "paths": [str(self.tmp / "a"), str(self.tmp / "b")],
        })
        self.assertTrue(result["ok"])
        self.assertEqual(result["project"]["paths"], [str(self.tmp / "a"), str(self.tmp / "b")])
        self.assertEqual(result["project"]["path"], str(self.tmp / "a"))
        self.assertEqual(
            self.api.list_project_paths(self.project.id)["paths"],
            [str(self.tmp / "a"), str(self.tmp / "b")],
        )

    def test_choose_path_validates_membership(self):
        project = self.store.get_project(self.project.id)
        self.assertEqual(self.api._choose_path(project), str(self.tmp / "a"))
        self.assertEqual(self.api._choose_path(project, str(self.tmp / "b")), str(self.tmp / "b"))
        with self.assertRaises(bridge.ValidationError):
            self.api._choose_path(project, str(self.tmp / "zzz"))

    def test_start_vibe_coding_uses_chosen_path(self):
        with mock.patch("project_harness.bridge.aicoder.launch") as launch:
            launch.return_value = {"ok": True}
            result = self.api.start_vibe_coding(
                self.item.id, "opencode", "hello", str(self.tmp / "b")
            )
            self.assertTrue(result["ok"])
            launch.assert_called_once_with("opencode", str(self.tmp / "b"), "hello")

    def test_verify_item_runs_in_chosen_path(self):
        (self.tmp / "b").mkdir()
        self.api.save_item_verification(self.item.id, {"command": "echo ok"})
        with mock.patch("project_harness.bridge.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            self.api.verify_item(self.item.id, str(self.tmp / "b"))
            self.assertEqual(run.call_args.kwargs.get("cwd"), str(self.tmp / "b"))


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "api.db")
        self.addCleanup(self.store.close)
        self.dialogs = FakeDialogs()
        self.api = Api(self.store, mode="window")
        self.api._attach_dialogs(self.dialogs)
        self.blog = self.store.create_project(
            "博客系统", description="个人博客", path=str(self.tmp)
        )
        self.login = self.store.create_work_item(
            self.blog.id, "用户登录", outcome="能进入首页", priority="high"
        )

    def make_type(self, name="技术支持", prefix="SUP", **fields):
        return self.api.save_item_type({"name": name, "prefix": prefix, **fields})["type"]


    # ── 契约 ────────────────────────────────────────────────

    def test_only_the_intended_methods_are_public(self):
        # pywebview 会把对象上所有非下划线属性挂到 window.pywebview.api 上
        self.assertEqual({n for n in dir(self.api) if not n.startswith("_")}, PUBLIC_METHODS)

    def test_pywebview_sees_the_real_parameter_names(self):
        # pywebview 用 getfullargspec().args 生成 JS 包装函数的形参，装饰器不能把它弄丢
        for name in PUBLIC_METHODS:
            self.assertEqual(inspect.getfullargspec(getattr(self.api, name)).args[0], "self", name)
        self.assertEqual(inspect.getfullargspec(self.api.save_project).args, ["self", "data"])
        self.assertEqual(inspect.getfullargspec(self.api.save_work_item).args,
                         ["self", "project_id", "data"])
        # type 排在最后：前端按位置传参，不指定类型时看到的是全部类型
        self.assertEqual(inspect.getfullargspec(self.api.list_work_items).args,
                         ["self", "project_id", "status", "priority", "keyword", "type", "iteration_id"])
        self.assertEqual(inspect.getfullargspec(self.api.set_work_item_status).args,
                         ["self", "item_id", "status"])
        self.assertEqual(inspect.getfullargspec(self.api.save_item_type).args,
                         ["self", "data"])
        self.assertEqual(inspect.getfullargspec(self.api.save_test_case).args,
                         ["self", "project_id", "data"])
        self.assertEqual(inspect.getfullargspec(self.api.set_test_run).args,
                         ["self", "plan_id", "case_id", "result", "note"])
        self.assertEqual(inspect.getfullargspec(self.api.list_test_cases).args,
                         ["self", "project_id", "status", "keyword"])

    def test_app_info(self):
        info = self.api.app_info()
        self.assertTrue(info["ok"])
        self.assertEqual(info["version"], __version__)
        self.assertEqual(info["db_path"], str(self.store.db_path))
        self.assertEqual((info["mode"], info["has_dialogs"]), ("window", True))
        self.assertEqual(info["settings"], {})
        # 需求、缺陷是内置的两种工单类型
        self.assertEqual([t["key"] for t in info["types"]], ["requirement", "bug"])
        self.assertEqual([t["prefix"] for t in info["types"]], ["REQ", "BUG"])

    # ── 只读 ────────────────────────────────────────────────

    def test_list_projects_returns_envelopes(self):
        result = self.api.list_projects()
        self.assertTrue(result["ok"])
        self.assertEqual([p["name"] for p in result["projects"]], ["博客系统"])
        self.assertEqual((result["projects"][0]["total"], result["projects"][0]["done"]), (1, 0))
        self.store.update_project(self.blog.id, status="archived")
        self.assertEqual(self.api.list_projects()["projects"], [])
        self.assertEqual(len(self.api.list_projects(True)["projects"]), 1)

    def test_projects_overview_summarizes_status_and_phase(self):
        self.store.create_iteration(self.blog.id, "阶段 3 · 主题设计", end_at="2026-12-22")
        second = self.store.create_work_item(self.blog.id, "文章分页", status="done")
        result = self.api.projects_overview()
        self.assertTrue(result["ok"])
        overview = result["projects"][0]
        self.assertEqual(overview["name"], "博客系统")
        self.assertEqual((overview["total"], overview["done"], overview["open"]), (2, 1, 1))
        self.assertEqual(overview["percent"], 50)
        self.assertEqual(overview["iteration"]["name"], "阶段 3 · 主题设计")
        self.assertEqual(overview["deadline"], "12-22")
        self.assertEqual(overview["next_item"]["title"], "用户登录")
        self.assertEqual(overview["next_item"]["status"], "todo")
        self.store.update_work_item(second.id, status="cancelled")
        self.assertEqual(self.api.projects_overview()["projects"][0]["percent"], 0)
        self.store.update_project(self.blog.id, status="archived")
        self.assertEqual(self.api.projects_overview()["projects"], [])
        self.assertEqual(len(self.api.projects_overview(True)["projects"]), 1)

    def test_projects_overview_lists_in_progress_items_by_due_date(self):
        second = self.store.create_work_item(
            self.blog.id, "文章分页", status="in_progress", end_at="2026-12-30"
        )
        self.store.create_work_item(
            self.blog.id, "评论审核", status="in_progress", end_at="2026-12-25"
        )
        undated = self.store.create_work_item(self.blog.id, "还没有截止期", status="in_progress")
        done = self.store.create_work_item(
            self.blog.id, "已完成的", status="done", end_at="2026-12-20"
        )
        other = self.store.create_project("接口网关")
        self.store.create_work_item(
            other.id, "网关重试", status="in_progress", end_at="2026-12-28"
        )

        result = self.api.projects_overview()
        self.assertTrue(result["ok"])
        titles = [row["title"] for row in result["active_items"]]
        # 截止期近的在前，没截止期的排最后；只有进行中（role=in_progress）的工单进来
        self.assertEqual(titles, ["评论审核", "网关重试", "文章分页", "还没有截止期"])
        first = result["active_items"][0]
        self.assertEqual(first["project_id"], self.blog.id)
        self.assertEqual(first["project_name"], "博客系统")
        self.assertEqual(first["ref"], "REQ-003")
        self.assertEqual(first["status_label"], "进行中")
        self.assertEqual(first["end_at"], "2026-12-25")
        self.assertEqual(first["type"], "requirement")
        ids = [row["id"] for row in result["active_items"]]
        self.assertNotIn(done.id, ids)
        self.assertNotIn(self.login.id, ids)
        self.assertEqual(second.end_at, "2026-12-30")
        self.assertIn(undated.id, ids)

        # 归档项目的工单跟着项目一起收起来，include_archived=True 才出现
        self.store.update_project(other.id, status="archived")
        self.assertEqual(
            [row["title"] for row in self.api.projects_overview()["active_items"]],
            ["评论审核", "文章分页", "还没有截止期"],
        )
        self.assertEqual(
            [row["title"] for row in self.api.projects_overview(True)["active_items"]],
            ["评论审核", "网关重试", "文章分页", "还没有截止期"],
        )

    def test_list_work_items_returns_filtered_rows_with_full_stats(self):
        self.store.create_work_item(self.blog.id, "文章分页", status="in_progress")
        result = self.api.list_work_items(self.blog.id, priority="high")
        self.assertEqual([r["title"] for r in result["items"]], ["用户登录"])
        # stats 跟着类型走（这里没指定类型，也就是两种类型合计）
        self.assertEqual(result["stats"], {"todo": 1, "in_progress": 1, "done": 0, "cancelled": 0})
        self.assertEqual((result["project"]["total"], result["project"]["done"]), (2, 0))
        self.assertEqual(result["items"][0]["ref"], "REQ-001")
        self.assertEqual(result["counts"], {"requirement": 2, "bug": 0})

    def test_overall_stats_ignore_type_and_filters(self):
        self.store.create_work_item(self.blog.id, "另一个需求", status="done", priority="low")
        self.store.create_work_item(self.blog.id, "登录后白屏", type="bug", status="in_progress")
        result = self.api.list_work_items(
            self.blog.id, status="done", priority="high", keyword="登录", type="requirement",
        )
        self.assertEqual(result["items"], [])
        self.assertEqual(result["stats"], {"todo": 1, "in_progress": 0, "done": 1, "cancelled": 0})
        self.assertEqual(result["overall_stats"], {"todo": 1, "in_progress": 1, "done": 1, "cancelled": 0})

    def test_list_work_items_for_missing_project(self):
        self.assertEqual(self.api.list_work_items("missing")["kind"], "not_found")

    def test_list_work_items_filters_by_type_and_counts_each_tab(self):
        bug = self.store.create_work_item(self.blog.id, "登录后白屏", type="bug")

        bugs = self.api.list_work_items(self.blog.id, type="bug")
        self.assertEqual([r["ref"] for r in bugs["items"]], ["BUG-001"])
        # stats 跟着类型走；overall_stats 是项目全量总览，不随类型或筛选变化
        self.assertEqual(bugs["stats"], {"todo": 1, "in_progress": 0, "done": 0, "cancelled": 0})
        self.assertEqual(bugs["overall_stats"], {"todo": 2, "in_progress": 0, "done": 0, "cancelled": 0})
        self.assertEqual(bugs["counts"], {"requirement": 1, "bug": 1})
        self.assertEqual((bugs["project"]["total"], bugs["project"]["done"]), (1, 0))
        self.assertEqual(bugs["types"][1]["name"], "缺陷")

        requirements = self.api.list_work_items(self.blog.id, type="requirement")
        self.assertEqual([r["ref"] for r in requirements["items"]], ["REQ-001"])
        self.assertEqual(requirements["counts"], {"requirement": 1, "bug": 1})
        # 不指定类型时两种都列出来
        self.assertEqual(
            [r["ref"] for r in self.api.list_work_items(self.blog.id)["items"]],
            ["REQ-001", "BUG-001"],
        )
        self.assertEqual(self.api.list_work_items(self.blog.id, type="idea")["kind"], "validation")
        self.assertEqual(self.api.list_work_items(self.blog.id, type="idea")["field"], "type")

    def test_build_prompt(self):
        result = self.api.build_prompt(self.login.id)
        self.assertEqual(result["ref"], "REQ-001")
        self.assertIn("请为项目「博客系统」实现以下需求。", result["content"])

    def test_prompt_pool_seeds_builtin_templates(self):
        got = self.api.list_prompt_templates(self.blog.id)
        names = {t["name"]: t["builtin"] for t in got["templates"]}
        self.assertTrue(names.get("需求默认"))
        self.assertTrue(names.get("缺陷默认"))
        self.assertTrue(any(v["name"] == "title" for v in got["variables"]))

    def test_default_prompt_by_item_type(self):
        # 需求工单没显式选用时回退「需求默认」，缺陷回退「缺陷默认」
        self.assertIn("实现以下需求", self.api.preview_item_prompt(self.login.id)["content"])
        bug = self.store.create_work_item(self.blog.id, "登录白屏", type="bug")
        self.assertIn("修复项目", self.api.preview_item_prompt(bug.id)["content"])

    def test_preview_renders_given_template(self):
        preview = self.api.preview_item_prompt(self.login.id, "工单 {{ref}} {{title}}")
        self.assertEqual(preview["ref"], "REQ-001")
        self.assertIn("REQ-001", preview["content"])
        self.assertIn("用户登录", preview["content"])

    def test_create_and_bind_custom_prompt(self):
        created = self.api.save_prompt_template(self.blog.id, "", "精简", "{{ref}} 只做这件事")
        template = created["template"]
        self.assertFalse(template["builtin"])
        self.assertEqual(template["name"], "精简")
        listed = self.api.list_prompt_templates(self.blog.id)["templates"]
        self.assertIn("精简", [row["name"] for row in listed])

        # 绑定到工单后，预览用这条自定义提示词
        self.api.set_item_prompt_template(self.login.id, template["id"])
        preview = self.api.preview_item_prompt(self.login.id)
        self.assertIn("只做这件事", preview["content"])
        self.assertIn("REQ-001", preview["content"])

        # 删除后工单回退默认，预览不再用它
        self.api.delete_prompt_template(template["id"])
        self.assertEqual(self.store.get_work_item(self.login.id).prompt_template_id, "")
        self.assertNotIn("只做这件事", self.api.preview_item_prompt(self.login.id)["content"])

    def test_builtin_prompt_cannot_be_deleted(self):
        builtin = next(
            t for t in self.api.list_prompt_templates(self.blog.id)["templates"] if t["builtin"]
        )
        result = self.api.delete_prompt_template(builtin["id"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "validation")

    def test_project_variables_roundtrip(self):
        saved = self.api.save_project_variables(
            self.blog.id, [{"key": "greeting", "value": "你好", "remark": "问候"}]
        )
        self.assertEqual(saved["variables"], [{"key": "greeting", "value": "你好", "remark": "问候"}])
        got = self.api.get_project_variables(self.blog.id)
        self.assertEqual(got["variables"][0]["remark"], "问候")
        preview = self.api.preview_item_prompt(self.login.id, "{{greeting}}打头", {"greeting": "你好"})
        self.assertIn("你好打头", preview["content"])

    def test_preview_uses_saved_variables(self):
        self.api.save_project_variables(self.blog.id, [{"key": "greeting", "value": "你好", "remark": ""}])
        tpl = self.api.save_prompt_template(self.blog.id, "", "带变量", "{{greeting}} · {{title}}")["template"]
        self.api.set_item_prompt_template(self.login.id, tpl["id"])
        preview = self.api.preview_item_prompt(self.login.id)
        self.assertIn("你好", preview["content"])
        self.assertIn("用户登录", preview["content"])

    def test_global_prompts_seeded_and_editable(self):
        got = self.api.list_global_prompts()
        names = [t["name"] for t in got["templates"]]
        self.assertIn("需求默认", names)
        self.assertIn("缺陷默认", names)
        saved = self.api.save_global_prompt("requirement", "全局需求 {{ref}}")
        self.assertEqual(saved["template"]["content"], "全局需求 {{ref}}")

    def test_new_project_copies_global_prompt(self):
        self.api.save_global_prompt("requirement", "全局需求 {{ref}}")
        project = self.store.create_project("全局套用")
        tpl = next(
            t for t in self.api.list_prompt_templates(project.id)["templates"] if t["name"] == "需求默认"
        )
        self.assertEqual(tpl["content"], "全局需求 {{ref}}")

    def test_exports(self):
        titled = self.store.create_work_item(self.blog.id, "带/斜杠:的名字")
        result = self.api.export_work_item(titled.id)
        self.assertEqual(result["filename"], "REQ-002-带_斜杠_的名字.md")
        self.assertIn("# REQ-002 带/斜杠:的名字", result["content"])

        document = self.api.export_project(self.blog.id)
        self.assertEqual(document["filename"], "博客系统-工单文档.md")
        self.assertIn("| REQ-001 | 用户登录 |", document["content"])

    def test_bug_exports_use_the_bug_wording(self):
        bug = self.store.create_work_item(
            self.blog.id, "登录后白屏", type="bug", outcome="能正常进入首页",
            start_at="2026-12-20",
        )
        exported = self.api.export_work_item(bug.id)
        self.assertEqual(exported["filename"], "BUG-001-登录后白屏.md")
        self.assertIn("# BUG-001 登录后白屏", exported["content"])
        self.assertIn("## 期望结果", exported["content"])
        self.assertIn("开始：2026-12-20", exported["content"])

        self.assertIn("请修复项目「博客系统」的以下缺陷。", self.api.build_prompt(bug.id)["content"])

        # 导出整个项目时需求和缺陷都在同一份文档里，文件名不变
        document = self.api.export_project(self.blog.id)
        self.assertEqual(document["filename"], "博客系统-工单文档.md")
        self.assertIn("| REQ-001 | 用户登录 |", document["content"])
        self.assertIn("## 缺陷清单", document["content"])
        self.assertIn("| BUG-001 | 登录后白屏 |", document["content"])

    def test_custom_type_exports_use_its_own_wording(self):
        support = self.make_type(detail_title="问题描述", extra_title="处理结果")
        ticket = self.store.create_work_item(
            self.blog.id, "导出失败", type=support["key"], status="in_progress"
        )
        exported = self.api.export_work_item(ticket.id)
        self.assertEqual(exported["filename"], "SUP-001-导出失败.md")
        self.assertIn("类型：技术支持", exported["content"])
        self.assertIn("## 问题描述", exported["content"])
        self.assertIn("## 处理结果", exported["content"])
        self.assertIn("状态：进行中", exported["content"])

        prompt = self.api.build_prompt(ticket.id)["content"]
        self.assertIn("请处理项目「博客系统」的以下技术支持。", prompt)
        self.assertIn("### 处理结果", prompt)

        document = self.api.export_project(self.blog.id)["content"]
        self.assertIn("## 技术支持清单", document)
        self.assertIn("| SUP-001 | 导出失败 | 进行中 | 中 |", document)

    # ── 项目 ────────────────────────────────────────────────

    def test_save_project_creates_then_updates(self):
        created = self.api.save_project({
            "name": "  新项目  ", "description": "第一版", "status": "paused", "path": "D:/x",
        })
        self.assertEqual((created["ok"], created["created"]), (True, True))
        project = created["project"]
        self.assertEqual((project["name"], project["status"], project["path"]),
                         ("新项目", "paused", "D:/x"))

        updated = self.api.save_project({"id": project["id"], "name": "改名", "extra": "忽略"})
        self.assertEqual((updated["created"], updated["project"]["name"]), (False, "改名"))
        # 没提交的字段保持不变
        self.assertEqual(updated["project"]["description"], "第一版")

    def test_save_project_reports_field_errors(self):
        blank = self.api.save_project({"name": "  "})
        self.assertEqual((blank["ok"], blank["kind"], blank["field"]), (False, "validation", "name"))
        self.assertIn("不能为空", blank["error"])

        duplicate = self.api.save_project({"name": "博客系统"})
        self.assertEqual((duplicate["ok"], duplicate["kind"], duplicate["field"]),
                         (False, "duplicate", "name"))

        missing = self.api.save_project({"id": "missing", "name": "x"})
        self.assertEqual(missing["kind"], "not_found")

    def test_save_project_rejects_malformed_data(self):
        for data in ("项目", ["项目"], {"name": 42}, {"name": "x", "status": 1}):
            result = self.api.save_project(data)
            self.assertEqual(result["kind"], "validation", data)

    def test_delete_project(self):
        self.assertTrue(self.api.delete_project(self.blog.id)["ok"])
        self.assertEqual(self.api.list_projects()["projects"], [])
        self.assertEqual(self.api.delete_project(self.blog.id)["kind"], "not_found")

    # ── 工单类型 ────────────────────────────────────────────

    def test_item_types_can_be_added_renamed_and_deleted(self):
        created = self.api.save_item_type({
            "name": "  技术支持  ", "prefix": " sup ", "detail_title": "问题描述",
            "extra_title": "处理结果",
        })
        self.assertEqual((created["ok"], created["created"]), (True, True))
        support = created["type"]
        self.assertEqual((support["name"], support["prefix"]), ("技术支持", "SUP"))
        self.assertEqual((support["detail"], support["extra"]), ("问题描述", "处理结果"))
        self.assertNotIn("status_labels", support)
        self.assertEqual([t["name"] for t in created["types"]], ["需求", "缺陷", "技术支持"])

        renamed = self.api.save_item_type({"key": support["key"], "name": "售后支持"})
        self.assertEqual((renamed["created"], renamed["type"]["name"]), (False, "售后支持"))
        self.assertEqual(renamed["type"]["prefix"], "SUP")  # 没提交的字段不变

        deleted = self.api.delete_item_type(support["key"])
        self.assertEqual([t["key"] for t in deleted["types"]], ["requirement", "bug"])

    def test_item_type_field_errors(self):
        blank = self.api.save_item_type({"name": "  "})
        self.assertEqual((blank["kind"], blank["field"]), ("validation", "name"))

        duplicate = self.api.save_item_type({"name": "需求"})
        self.assertEqual((duplicate["kind"], duplicate["field"]), ("duplicate", "name"))

        bad_prefix = self.api.save_item_type({"name": "运维", "prefix": "运维"})
        self.assertEqual((bad_prefix["kind"], bad_prefix["field"]), ("validation", "prefix"))

        taken = self.api.save_item_type({"name": "运维", "prefix": "req"})
        self.assertEqual((taken["kind"], taken["field"]), ("validation", "prefix"))
        self.assertIn("已经被别的类型用了", taken["error"])

        missing = self.api.save_item_type({"key": "missing", "name": "x"})
        self.assertEqual(missing["kind"], "not_found")
        self.assertEqual(self.api.save_item_type("bad")["kind"], "validation")

    def test_builtin_types_cannot_be_deleted(self):
        result = self.api.delete_item_type("bug")
        self.assertEqual((result["kind"], result["field"]), ("validation", "key"))
        self.assertIn("内置类型", result["error"])

    def test_a_type_with_items_cannot_be_deleted(self):
        support = self.make_type()
        self.store.create_work_item(self.blog.id, "导出失败", type=support["key"])
        result = self.api.delete_item_type(support["key"])
        self.assertEqual(result["kind"], "validation")
        self.assertIn("还有 1 条工单", result["error"])

    # ── 工单 ────────────────────────────────────────────────

    def test_save_work_item_creates_then_updates(self):
        created = self.api.save_work_item(self.blog.id, {
            "title": "标签管理", "description": "可以打标签", "status": "in_progress",
            "priority": "high",
        })
        self.assertEqual((created["ok"], created["created"]), (True, True))
        item = created["item"]
        self.assertEqual((item["ref"], item["title"], item["status"], item["priority"]),
                         ("REQ-002", "标签管理", "in_progress", "high"))

        updated = self.api.save_work_item(self.blog.id, {"id": item["id"], "title": "标签"})
        self.assertEqual((updated["created"], updated["item"]["title"]), (False, "标签"))
        self.assertEqual(updated["item"]["description"], "可以打标签")

    def test_save_work_item_reports_field_errors(self):
        blank = self.api.save_work_item(self.blog.id, {"title": ""})
        self.assertEqual((blank["kind"], blank["field"]), ("validation", "title"))
        self.assertEqual(self.api.save_work_item("missing", {"title": "x"})["kind"], "not_found")
        self.assertEqual(self.api.save_work_item(self.blog.id, "bad")["kind"], "validation")

    def test_save_work_item_creates_items_of_any_type_and_never_changes_the_type(self):
        support = self.make_type()
        created = self.api.save_work_item(self.blog.id, {
            "type": support["key"], "title": "导出的文件打不开", "status": "in_progress",
            "start_at": "2026-12-20", "end_at": "2026-12-31",
        })
        self.assertEqual((created["ok"], created["created"]), (True, True))
        item = created["item"]
        self.assertEqual((item["ref"], item["type"], item["type_name"]),
                         ("SUP-001", support["key"], "技术支持"))
        self.assertEqual((item["start_at"], item["end_at"]), ("2026-12-20", "2026-12-31"))

        # 修改时即使带着 type 也不会换类型
        updated = self.api.save_work_item(
            self.blog.id, {"id": item["id"], "title": "打不开", "type": "bug"}
        )
        self.assertEqual((updated["created"], updated["item"]["title"]), (False, "打不开"))
        self.assertEqual(updated["item"]["type"], support["key"])

    def test_unknown_type_is_rejected(self):
        result = self.api.save_work_item(self.blog.id, {"title": "x", "type": "nope"})
        self.assertEqual((result["kind"], result["field"]), ("validation", "type"))

    def test_numbers_are_counted_per_type(self):
        bug = self.store.create_work_item(self.blog.id, "登录后白屏", type="bug")
        self.assertEqual(bug.ref, "BUG-001")
        self.assertEqual(self.store.create_work_item(self.blog.id, "第二条").ref, "REQ-002")

    def test_save_work_item_reports_date_errors_on_the_date_field(self):
        backwards = self.api.save_work_item(self.blog.id, {
            "title": "排期", "start_at": "2026-12-20", "end_at": "2026-12-01",
        })
        self.assertEqual(
            (backwards["ok"], backwards["kind"], backwards["field"]), (False, "validation", "end_at")
        )
        self.assertIn("不能早于", backwards["error"])

        malformed = self.api.save_work_item(self.blog.id, {"title": "排期", "start_at": "明天"})
        self.assertEqual((malformed["ok"], malformed["field"]), (False, "start_at"))
        # 出错的两次都没有留下数据
        self.assertEqual([r["ref"] for r in self.api.list_work_items(self.blog.id)["items"]],
                         ["REQ-001"])

    def test_set_work_item_status(self):
        result = self.api.set_work_item_status(self.login.id, "done")
        self.assertEqual(result["item"]["status"], "done")
        invalid = self.api.set_work_item_status(self.login.id, "later")
        self.assertEqual((invalid["kind"], invalid["field"]), ("validation", "status"))

    def test_delete_work_item(self):
        self.assertTrue(self.api.delete_work_item(self.login.id)["ok"])
        self.assertEqual(self.api.list_work_items(self.blog.id)["items"], [])
        self.assertEqual(self.api.delete_work_item(self.login.id)["kind"], "not_found")

    def test_recycle_bin_restore_and_purge(self):
        # 删除 → 进回收站，列表里看不到
        self.assertTrue(self.api.delete_work_item(self.login.id)["ok"])
        listed = self.api.list_deleted_work_items(self.blog.id)
        self.assertEqual([row["ref"] for row in listed["items"]], [self.login.ref])
        # 恢复 → 回到工单列表，回收站清空
        restored = self.api.restore_work_item(self.login.id)
        self.assertTrue(restored["ok"])
        self.assertEqual(restored["item"]["deleted_at"], "")
        self.assertEqual(self.api.list_deleted_work_items(self.blog.id)["items"], [])
        self.assertTrue(any(row["id"] == self.login.id for row in self.api.list_work_items(self.blog.id)["items"]))
        # 再删一次后彻底删除 → 回收站里也没有了
        self.api.delete_work_item(self.login.id)
        self.assertTrue(self.api.purge_work_item(self.login.id)["ok"])
        self.assertEqual(self.api.list_deleted_work_items(self.blog.id)["items"], [])
        self.assertEqual(self.api.purge_work_item(self.login.id)["kind"], "not_found")

    def test_coding_tools_prompt_and_unknown_tool(self):
        tools = self.api.list_coding_tools()
        self.assertTrue(any(row["key"] == "opencode" for row in tools["tools"]))
        # 提示词带上工单编号与标题
        prompt = self.api.coding_prompt(self.login.id)
        self.assertTrue(prompt["ok"])
        self.assertIn(self.login.ref, prompt["prompt"])
        self.assertIn(self.login.title, prompt["prompt"])
        # 未加入白名单的工具直接拒绝，不会去启动任何进程
        bad = self.api.start_vibe_coding(self.login.id, "definitely-not-a-tool", "x")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["kind"], "validation")

    # ── 桌面能力 ─────────────────────────────────────────────

    def test_pick_folder(self):
        self.dialogs.folder = "D:/code/blog"
        self.assertEqual(self.api.pick_folder("D:/code"), {"ok": True, "path": "D:/code/blog"})
        self.assertEqual(self.dialogs.picked_initial, "D:/code")

        self.dialogs.folder = None  # 用户取消
        self.assertEqual(self.api.pick_folder(), {"ok": True, "path": ""})

    def test_save_text(self):
        result = self.api.save_text("REQ-001.md", "# 内容")
        self.assertEqual(result, {"ok": True, "saved": True, "path": "C:/out/REQ-001.md"})
        self.assertEqual(self.dialogs.saved, [("REQ-001.md", "# 内容")])

        self.dialogs.fail_with = OSError("磁盘已满")
        failed = self.api.save_text("x.md", "y")
        self.assertEqual((failed["ok"], failed["kind"]), (False, "io"))
        self.assertIn("磁盘已满", failed["error"])

    def test_dialogs_are_unsupported_in_browser_mode(self):
        api = Api(self.store, mode="browser")
        self.assertEqual(api.pick_folder(), {"ok": False, "unsupported": True})
        self.assertEqual(api.save_text("a", "b"), {"ok": False, "unsupported": True})
        self.assertFalse(api.app_info()["has_dialogs"])

    def test_open_folder(self):
        with mock.patch("project_harness.bridge.open_directory") as opener:
            self.assertTrue(self.api.open_folder(self.blog.id)["ok"])
        opener.assert_called_once_with(str(self.tmp))

        self.store.update_project(self.blog.id, path="")
        self.assertEqual(self.api.open_folder(self.blog.id)["kind"], "info")

        self.store.update_project(self.blog.id, path=str(self.tmp / "missing"))
        missing = self.api.open_folder(self.blog.id)
        self.assertEqual((missing["kind"], missing["ok"]), ("info", False))
        self.assertIn("找不到目录", missing["error"])

    # ── 设置 ────────────────────────────────────────────────

    def test_settings_are_stored_in_the_database(self):
        saved = self.api.save_setting("theme", "dark")
        self.assertEqual(saved, {"ok": True, "settings": {"theme": "dark"}})
        self.assertEqual(self.api.get_settings(), {"ok": True, "settings": {"theme": "dark"}})
        self.assertEqual(self.api.app_info()["settings"], {"theme": "dark"})
        self.assertEqual(settings_rows(self.store), {"theme": "dark"})  # 和项目、工单在同一个库里

    def test_save_setting_returns_every_setting_and_an_empty_value_clears(self):
        self.api.save_setting("theme", "dark")
        self.api.save_setting("last_project", self.blog.id)
        saved = self.api.save_setting("show_archived", "1")
        self.assertEqual(saved["settings"],
                         {"theme": "dark", "last_project": self.blog.id, "show_archived": "1"})
        cleared = self.api.save_setting("theme", "")
        self.assertEqual(cleared["settings"], {"last_project": self.blog.id, "show_archived": "1"})

    def test_save_setting_reports_invalid_input_as_envelopes(self):
        unknown = self.api.save_setting("font", "large")
        self.assertEqual((unknown["ok"], unknown["kind"], unknown["field"]),
                         (False, "validation", "setting"))
        bad_value = self.api.save_setting("theme", "neon")
        self.assertEqual((bad_value["ok"], bad_value["kind"]), (False, "validation"))
        self.assertEqual(self.store.get_settings(), {})

    def test_branding_settings_are_validated_and_stored(self):
        bad_name = self.api.save_setting("app_name", "x'; DROP TABLE settings; --")
        self.assertEqual((bad_name["ok"], bad_name["kind"], bad_name["field"]),
                         (False, "validation", "setting"))
        saved = self.api.save_setting("app_name", "我的工作台")
        self.assertEqual(saved["settings"], {"app_name": "我的工作台"})

        icon = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        bad_icon = self.api.save_setting("app_icon", "data:text/html;base64,PHNjcmlwdD4=")
        self.assertEqual((bad_icon["ok"], bad_icon["kind"]), (False, "validation"))
        saved = self.api.save_setting("app_icon", icon)
        self.assertEqual(saved["settings"], {"app_name": "我的工作台", "app_icon": icon})
        self.assertEqual(self.api.app_info()["settings"]["app_icon"], icon)
        cleared = self.api.save_setting("app_icon", "")
        self.assertEqual(cleared["settings"], {"app_name": "我的工作台"})

    def test_safe_filename(self):
        self.assertEqual(bridge.safe_filename('a<b>c:d|e?f*g"h/i.md'), "a_b_c_d_e_f_g_h_i.md")
        self.assertEqual(bridge.safe_filename("   "), "export")


class TestApiTests(unittest.TestCase):
    """测试管理：用例、计划、执行结果、失败提缺陷、导出。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "tests.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="window")
        self.project = self.store.create_project("商城")

    def makeCase(self, title="登录成功", **fields):
        return self.api.save_test_case(self.project.id, {"title": title, **fields})["case"]

    def test_save_and_list_test_cases(self):
        created = self.api.save_test_case(
            self.project.id,
            {"title": "登录成功", "steps": [{"action": "打开登录页", "expected": "看到表单"}]},
        )
        self.assertTrue(created["ok"])
        self.assertTrue(created["created"])
        case = created["case"]
        self.assertEqual((case["ref"], case["status_label"], case["priority_label"]),
                         ("TC-001", "可执行", "中"))
        self.assertEqual(case["steps"], [{"position": 1, "action": "打开登录页", "expected": "看到表单"}])

        listed = self.api.list_test_cases(self.project.id)
        self.assertEqual([entry["ref"] for entry in listed["cases"]], ["TC-001"])
        self.assertEqual(listed["counts"], {"draft": 0, "ready": 1, "deprecated": 0})

        # 只改标题时不动步骤；传了 steps 才整组替换
        updated = self.api.save_test_case(self.project.id, {"id": case["id"], "title": "登录成功（改）"})
        self.assertFalse(updated["created"])
        self.assertEqual(len(updated["case"]["steps"]), 1)
        replaced = self.api.save_test_case(self.project.id, {"id": case["id"], "steps": []})
        self.assertEqual(replaced["case"]["steps"], [])

    def test_case_validation_and_missing_rows(self):
        blank = self.api.save_test_case(self.project.id, {"title": "   "})
        self.assertEqual((blank["ok"], blank["kind"], blank["field"]), (False, "validation", "title"))
        wrong = self.api.save_test_case(self.project.id, {"title": "x", "steps": "不是列表"})
        self.assertEqual(wrong["kind"], "validation")
        gone = self.api.delete_test_case("nope")
        self.assertEqual((gone["ok"], gone["kind"]), (False, "not_found"))

    def test_plan_run_and_bug_flow(self):
        first = self.makeCase("登录成功")
        second = self.makeCase("下单成功")
        plan = self.api.save_test_plan(
            self.project.id, {"name": "第一轮回归", "case_ids": [first["id"], second["id"]]}
        )
        self.assertTrue(plan["created"])
        plan_id = plan["plan"]["id"]
        self.assertEqual((plan["plan"]["total"], plan["plan"]["status_label"]), (2, "未开始"))

        runs = self.api.list_test_runs(plan_id)
        self.assertEqual([run["case_ref"] for run in runs["runs"]], ["TC-001", "TC-002"])
        self.assertEqual(runs["progress"]["untested"], 2)

        done = self.api.set_test_run(plan_id, first["id"], "failed", "按钮没反应")
        self.assertEqual(done["run"]["result_label"], "失败")
        self.assertEqual(done["progress"]["failed"], 1)
        # 有人开始执行，计划从“未开始”变成“进行中”
        self.assertEqual(self.api.list_test_plans(self.project.id)["plans"][0]["status"], "running")

        bug = self.api.create_bug_from_run(plan_id, first["id"])
        self.assertTrue(bug["ok"])
        self.assertEqual(bug["item"]["type"], "bug")
        self.assertEqual(bug["run"]["bug_ref"], bug["item"]["ref"])
        self.assertIn("按钮没反应", bug["item"]["description"])

        # 整体替换清单：留下的用例保留结果
        replaced = self.api.set_plan_cases(plan_id, [first["id"]])
        self.assertEqual([(run["case_ref"], run["result"]) for run in replaced["runs"]],
                         [("TC-001", "failed")])
        self.assertEqual(replaced["plan"]["total"], 1)

    def test_plan_duplicate_name_and_bad_dates(self):
        self.api.save_test_plan(self.project.id, {"name": "第一轮"})
        duplicate = self.api.save_test_plan(self.project.id, {"name": "第一轮"})
        self.assertEqual((duplicate["kind"], duplicate["field"]), ("duplicate", "name"))
        bad = self.api.save_test_plan(
            self.project.id, {"name": "第二轮", "start_at": "2026-12-20", "end_at": "2026-12-01"}
        )
        self.assertEqual((bad["kind"], bad["field"]), ("validation", "end_at"))

    def test_code_tests_scan_and_run(self):
        root = self.tmp / "repo"
        (root / "app").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "app" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (root / "tests" / "test_calc.py").write_text(
            "from app.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
            encoding="utf-8",
        )
        self.api.save_project({"id": self.project.id, "path": str(root)})

        scanned = self.api.scan_code_tests(self.project.id)
        self.assertTrue(scanned["ok"])
        self.assertTrue(scanned["has_path"] and scanned["exists"])
        self.assertEqual([entry["path"] for entry in scanned["files"]], ["app/calc.py"])
        self.assertEqual([test["name"] for test in scanned["files"][0]["tests"]], ["test_add"])
        self.assertEqual(scanned["totals"]["tests"], 1)

        # 点了没有测试的文件：直接说清楚，不去跑
        refused = self.api.run_code_tests(self.project.id, "app/nope.py")
        self.assertFalse(refused["ok"])
        self.assertIn("还没有对应", refused["error"])

        # 真有测试的话，这里会真的起进程；没装 pytest 时返回 unavailable，装了就是真结果
        result = self.api.run_code_tests(self.project.id, "app/calc.py")
        self.assertTrue(result["ok"])
        self.assertEqual(result["test_files"], ["tests/test_calc.py"])
        self.assertIn(result["run"]["status"], {"passed", "failed", "unavailable", "error", "timeout"})

    def test_code_tests_run_orphan_file(self):
        root = self.tmp / "repo"
        (root / "tests").mkdir(parents=True)
        (root / "tests" / "test_standalone.py").write_text(
            "def test_true():\n    assert True\n", encoding="utf-8"
        )
        self.api.save_project({"id": self.project.id, "path": str(root)})

        scanned = self.api.scan_code_tests(self.project.id)
        self.assertEqual(scanned["files"], [])
        self.assertEqual([item["path"] for item in scanned["orphans"]], ["tests/test_standalone.py"])

        # 没有源文件可对应，但这个测试文件本身就能跑
        result = self.api.run_code_tests(self.project.id, "tests/test_standalone.py")
        self.assertTrue(result["ok"])
        self.assertEqual(result["test_files"], ["tests/test_standalone.py"])

    def test_code_tests_use_python_setting(self):
        """设置里填了解释器，跑代码测试就该用它，而不是回落到 PATH 上的 python。"""
        try:
            import pytest  # noqa: F401
        except ImportError:
            self.skipTest("这台机器没有 pytest")

        root = self.tmp / "repo"
        root.mkdir(parents=True)
        (root / "test_here.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
        self.api.save_project({"id": self.project.id, "path": str(root)})
        self.api.save_setting("python_path", sys.executable)

        result = self.api.run_code_tests(self.project.id, "test_here.py")
        self.assertTrue(result["ok"])
        self.assertEqual(result["run"]["status"], "passed")
        self.assertEqual(result["run"]["summary"]["passed"], 1)

        # 清掉设置，别让这台机器的解释器影响同一个库里后面的用例
        self.api.save_setting("python_path", "")

    def test_code_tests_without_path(self):
        blank = self.api.scan_code_tests(self.project.id)
        self.assertFalse(blank["has_path"])
        self.assertEqual(blank["files"], [])
        self.assertFalse(self.api.run_code_tests(self.project.id, "")["ok"])

        self.api.save_project({"id": self.project.id, "path": str(self.tmp / "现在就没了")})
        missing = self.api.scan_code_tests(self.project.id)
        self.assertTrue(missing["has_path"])
        self.assertFalse(missing["exists"])
        self.assertIn("路径不存在", missing["error"])

    def test_detect_runners_probes_project_environment(self):
        """「自动识别」把当前项目路径交给探测函数；没有项目或没填路径时探测本机环境。"""
        payload = {"python": {"command": "py -3", "version": "Python 3.14.3", "pytest": "pytest 9.0.3"},
                   "php": None, "phpunit": None}
        with mock.patch.object(bridge.codetests, "probe_environment", return_value=payload) as probe:
            result = self.api.detect_runners("")
        self.assertTrue(result["ok"])
        self.assertEqual(result["python"]["command"], "py -3")
        probe.assert_called_once_with(None)

        root = self.tmp / "repo"
        root.mkdir()
        self.api.save_project({"id": self.project.id, "path": str(root)})
        with mock.patch.object(bridge.codetests, "probe_environment", return_value=payload) as probe:
            self.api.detect_runners(self.project.id)
        probe.assert_called_once_with(str(root))

    def test_check_environment_returns_tool_statuses(self):
        """环境监测把 Git / npm / openspec / LeanSpec / Go / PHP / Java 的安装与版本原样带回前端。"""
        payload = [
            {"key": "git", "name": "Git", "installed": True, "version": "git version 2.55.0",
             "path": "C:/Git/git.exe", "hint": "版本控制命令行"},
            {"key": "npm", "name": "npm", "installed": False, "version": "", "path": "",
             "hint": "Node.js 包管理器"},
            {"key": "leanspec", "name": "LeanSpec", "installed": True, "version": "0.11.0",
             "path": "C:/node/leanspec.cmd", "hint": "轻量级规格驱动开发工具"},
        ]
        with mock.patch.object(bridge.environment, "probe_tools", return_value=payload) as probe:
            result = self.api.check_environment()
        probe.assert_called_once_with()
        self.assertEqual(result, {"ok": True, "tools": payload})

    def test_exports(self):
        case = self.makeCase("登录成功", steps=[{"action": "打开登录页", "expected": "看到表单"}])
        plan = self.api.save_test_plan(self.project.id, {"name": "第一轮", "case_ids": [case["id"]]})["plan"]
        self.api.set_test_run(plan["id"], case["id"], "passed")

        cases_doc = self.api.export_test_cases(self.project.id)
        self.assertEqual(cases_doc["filename"], "商城-测试用例.md")
        self.assertIn("| TC-001 | 登录成功 |", cases_doc["content"])
        self.assertIn("| 1 | 打开登录页 | 看到表单 |", cases_doc["content"])

        plan_doc = self.api.export_test_plan(plan["id"])
        self.assertEqual(plan_doc["filename"], "商城-测试计划-第一轮.md")
        self.assertIn("通过 1", plan_doc["content"])


class ProjectFilesApiTestCase(ApiTestCase):
    """项目资料：一次性快照、虚拟相对路径、实时缺失检测。"""

    def test_pick_files_and_material_folder(self):
        self.dialogs.files = ["D:/docs/a.pdf", "D:/docs/b.pdf"]
        result = self.api.pick_files("D:/docs")
        self.assertEqual(result, {"ok": True, "paths": ["D:/docs/a.pdf", "D:/docs/b.pdf"]})
        self.assertEqual(self.dialogs.picked_initial, "D:/docs")
        self.dialogs.files = []
        self.assertEqual(self.api.pick_files(), {"ok": True, "paths": []})
        self.dialogs.folder = "D:/docs/设计稿"
        self.assertEqual(
            self.api.pick_material_folder(), {"ok": True, "path": "D:/docs/设计稿"}
        )

    def test_snapshot_folder_expands_files_into_virtual_paths(self):
        root = self.tmp / "设计稿"
        (root / "v1").mkdir(parents=True)
        (root / "v1" / "a.png").write_text("aaaa", encoding="utf-8")
        (root / "readme.md").write_text("hi", encoding="utf-8")
        (root / ".hidden.txt").write_text("no", encoding="utf-8")
        (root / ".git").mkdir()
        (root / ".git" / "config").write_text("no", encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "pkg.js").write_text("no", encoding="utf-8")

        result = self.api.save_project_files(self.blog.id, [str(root)], vprefix="产品资料")
        self.assertTrue(result["ok"])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(
            [(f["vpath"], f["name"], f["size"]) for f in result["added"]],
            [
                ("产品资料/设计稿/readme.md", "readme.md", 2),
                ("产品资料/设计稿/v1/a.png", "a.png", 4),
            ],
        )
        self.assertTrue(all(not f["missing"] for f in result["added"]))
        self.assertEqual(len(self.api.list_project_files(self.blog.id)["files"]), 2)

    def test_file_kind_is_derived_from_extension(self):
        cases = [
            ("需求.md", "document", "文档"),
            ("截图.PNG", "image", "图片"),
            ("演示.mp4", "video", "视频"),
            ("录音.mp3", "audio", "音频"),
            ("打包.zip", "file", "文件"),
            ("README", "file", "文件"),
        ]
        for name, kind, label in cases:
            doc = self.tmp / name
            doc.write_text("x", encoding="utf-8")
            file = self.api.save_project_file(self.blog.id, str(doc), name)["file"]
            self.assertEqual((file["kind"], file["kind_label"]), (kind, label), name)

    def test_snapshot_is_one_off_and_missing_is_live(self):
        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        added = self.api.save_project_files(self.blog.id, [str(doc)])["added"]
        self.assertEqual(len(added), 1)
        file_id = added[0]["id"]
        # 磁盘上新增文件不会被自动登记，删掉已登记文件也不会删掉记录
        (self.tmp / "新增.md").write_text("v2", encoding="utf-8")
        doc.unlink()
        files = self.api.list_project_files(self.blog.id)["files"]
        self.assertEqual([f["vpath"] for f in files], ["需求.md"])
        self.assertTrue(files[0]["missing"])
        failed = self.api.open_project_file(file_id)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["kind"], "info")

    def test_duplicate_entries_are_skipped_without_aborting_batch(self):
        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        first = self.api.save_project_files(self.blog.id, [str(doc)])
        self.assertEqual(len(first["added"]), 1)
        second = self.api.save_project_files(self.blog.id, [str(doc)])
        self.assertEqual(second["added"], [])
        self.assertEqual(len(second["skipped"]), 1)
        self.assertIn("已经登记过", second["skipped"][0]["reason"])

    def test_update_relocate_and_delete_file(self):
        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        file = self.api.save_project_file(self.blog.id, str(doc), "需求/说明.md")["file"]
        updated = self.api.update_project_file(
            file["id"], {"vpath": "设计稿/说明.md", "note": "定稿"}
        )["file"]
        self.assertEqual(updated["vpath"], "设计稿/说明.md")
        self.assertEqual(updated["note"], "定稿")
        new_path = self.tmp / "归档.md"
        doc.rename(new_path)
        moved = self.api.relocate_project_file(file["id"], str(new_path))["file"]
        self.assertEqual(moved["vpath"], "设计稿/说明.md")
        self.assertFalse(moved["missing"])
        self.assertEqual(self.api.delete_project_file(file["id"]), {"ok": True})
        self.assertEqual(self.api.list_project_files(self.blog.id)["files"], [])

    def test_folder_create_list_and_delete(self):
        folder = self.api.save_project_folder(self.blog.id, "产品资料/设计稿")["folder"]
        self.assertEqual(folder["path"], "产品资料/设计稿")
        self.assertEqual(folder["name"], "设计稿")
        self.assertEqual(folder["folder"], "产品资料")
        # 祖先层级自动补齐，列表按路径排序带回 folders
        listing = self.api.list_project_files(self.blog.id)
        self.assertEqual(
            [f["path"] for f in listing["folders"]], ["产品资料", "产品资料/设计稿"]
        )
        dup = self.api.save_project_folder(self.blog.id, "产品资料/设计稿")
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["field"], "path")
        bad = self.api.save_project_folder(self.blog.id, "../x")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["field"], "path")
        # 删除文件夹连同其中的资料登记一起移除，本机原文件还在
        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        self.api.save_project_file(self.blog.id, str(doc), "产品资料/设计稿/需求.md")
        removed = self.api.delete_project_folder(folder["id"])
        self.assertTrue(removed["ok"])
        self.assertEqual(removed["removed"], {"folders": 1, "files": 1})
        self.assertTrue(doc.is_file())
        listing = self.api.list_project_files(self.blog.id)
        self.assertEqual([f["path"] for f in listing["folders"]], ["产品资料"])
        self.assertEqual(listing["files"], [])

    def test_files_auto_fill_folder_rows(self):
        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        self.api.save_project_file(self.blog.id, str(doc), "设计稿/v1/需求.md")
        listing = self.api.list_project_files(self.blog.id)
        self.assertEqual([f["path"] for f in listing["folders"]], ["设计稿", "设计稿/v1"])

    def test_invalid_paths_return_validation_envelopes(self):
        bad = self.api.save_project_files(self.blog.id, [])
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["field"], "paths")
        bad = self.api.save_project_file(self.blog.id, "D:/docs/a.pdf", "../a.pdf")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["field"], "vpath")

    def test_files_are_project_level_only(self):
        names = (
            "list_project_files", "save_project_files", "save_project_file",
            "update_project_file", "relocate_project_file", "delete_project_file",
            "open_project_file", "open_project_file_folder",
        )
        for name in names:
            self.assertNotIn("item_id", inspect.signature(getattr(Api, name)).parameters, name)
        self.assertNotIn("item_id", bridge.PROJECT_FILE_FIELDS)

        doc = self.tmp / "需求.md"
        doc.write_text("v1", encoding="utf-8")
        file = self.api.save_project_file(self.blog.id, str(doc))["file"]
        self.assertNotIn("item_id", file)
        updated = self.api.update_project_file(
            file["id"], {"note": "定稿", "item_id": "x"}
        )["file"]
        self.assertEqual(updated["note"], "定稿")
        self.assertNotIn("item_id", updated)


class ClosureApiTestCase(ApiTestCase):
    """P0 闭环：关联用例、验收命令、交接包、运行记录与完成门禁。"""

    def setUp(self):
        super().setUp()
        self.case = self.store.create_test_case(
            self.blog.id,
            "邮箱登录成功",
            steps=[{"action": "打开登录页", "expected": "看到表单"}],
        )

    def test_link_and_unlink_case(self):
        result = self.api.link_work_item_case(self.login.id, self.case.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["case"]["case_ref"], "TC-001")
        self.assertEqual([c["ref"] for c in result["cases"]], ["TC-001"])
        listed = self.api.list_work_item_cases(self.login.id)
        self.assertEqual([c["ref"] for c in listed["cases"]], ["TC-001"])
        self.assertEqual(listed["cases"][0]["steps"][0]["action"], "打开登录页")
        reverse = self.api.list_case_work_items(self.case.id)
        self.assertEqual([i["id"] for i in reverse["items"]], [self.login.id])
        self.api.unlink_work_item_case(self.login.id, self.case.id)
        self.assertEqual(self.api.list_work_item_cases(self.login.id)["cases"], [])

    def test_link_rejects_cross_project_case(self):
        other = self.store.create_project("另一个")
        foreign = self.store.create_test_case(other.id, "别项目的用例")
        result = self.api.link_work_item_case(self.login.id, foreign.id)
        self.assertFalse(result["ok"])
        self.assertEqual(result["field"], "case_id")

    # ── 工单参考文档 ────────────────────────────────────────

    def test_attach_registers_and_links_files(self):
        doc = self.tmp / "需求说明书.md"
        doc.write_text("v1", encoding="utf-8")
        sub = self.tmp / "sub"
        sub.mkdir()
        same_name = sub / "需求说明书.md"
        same_name.write_text("v2", encoding="utf-8")
        result = self.api.attach_item_files(self.blog.id, self.login.id, [str(doc), str(same_name)])
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["skipped"], [])
        vpaths = [f["vpath"] for f in result["files"]]
        # 虚拟路径落在 参考文档/<工单编号>/ 下，同名不同路径自动加序号
        self.assertIn(f"参考文档/{self.login.ref}/需求说明书.md", vpaths)
        self.assertIn(f"参考文档/{self.login.ref}/需求说明书-2.md", vpaths)
        listed = self.api.list_item_files(self.login.id)
        self.assertEqual(len(listed["files"]), 2)

    def test_attach_reuses_registered_paths_and_skips_bad_ones(self):
        doc = self.tmp / "接口文档.md"
        doc.write_text("v1", encoding="utf-8")
        first = self.api.attach_item_files(self.blog.id, self.login.id, [str(doc)])
        self.assertEqual(first["added"], 1)
        # 同一路径再次关联：复用登记记录，不产生重复资料
        second = self.api.attach_item_files(
            self.blog.id, self.login.id, [str(doc), str(self.tmp / "不存在.md")]
        )
        self.assertEqual(second["added"], 1)
        self.assertEqual(len(second["files"]), 1)
        self.assertEqual(len(second["skipped"]), 1)
        self.assertEqual(
            scalar(self.store.db_path, "SELECT COUNT(*) FROM project_files"), 1
        )

    def test_attach_validates_input_and_project(self):
        empty = self.api.attach_item_files(self.blog.id, self.login.id, [])
        self.assertFalse(empty["ok"])
        self.assertEqual(empty["field"], "paths")
        other = self.store.create_project("另一个")
        wrong = self.api.attach_item_files(other.id, self.login.id, ["x"])
        self.assertFalse(wrong["ok"])

    def test_detach_only_removes_the_link(self):
        doc = self.tmp / "需求说明书.md"
        doc.write_text("v1", encoding="utf-8")
        attached = self.api.attach_item_files(self.blog.id, self.login.id, [str(doc)])
        file_id = attached["files"][0]["id"]
        result = self.api.detach_item_file(self.login.id, file_id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"], [])
        # 只解除关联：资料登记记录还在
        self.assertEqual(
            scalar(self.store.db_path, "SELECT COUNT(*) FROM project_files"), 1
        )

    def test_verification_save_and_get(self):
        saved = self.api.save_item_verification(self.login.id, {"command": "python -c 'print(1)'"})
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["verification"]["command"], "python -c 'print(1)'")
        self.assertEqual(saved["verification"]["last_result_label"], "未执行")
        fetched = self.api.get_item_verification(self.login.id)
        self.assertEqual(fetched["verification"]["command"], "python -c 'print(1)'")

    def test_build_handoff_markdown_and_json(self):
        self.api.link_work_item_case(self.login.id, self.case.id)
        doc = self.tmp / "设计稿.png"
        doc.write_text("img", encoding="utf-8")
        self.api.save_project_file(self.blog.id, str(doc), "设计稿/a.png")
        missing = self.tmp / "gone.md"
        self.api.save_project_file(self.blog.id, str(missing), "文档/gone.md")
        self.api.save_item_verification(self.login.id, {"command": "python -m pytest"})

        md = self.api.build_handoff(self.login.id)
        self.assertTrue(md["ok"])
        text = md["content"]
        self.assertIn("# REQ-001 用户登录", text)
        self.assertIn("### TC-001 邮箱登录成功", text)
        self.assertIn("`设计稿/a.png`", text)
        self.assertIn("`文档/gone.md`（文件已移动）", text)
        self.assertIn("python -m pytest", text)
        self.assertIn("## 回填清单", text)
        self.assertEqual(md["filename"], "REQ-001-交接包.md")
        self.assertEqual(md["run"]["kind"], "handoff")

        as_json = self.api.build_handoff(self.login.id, format="json")
        self.assertTrue(as_json["ok"])
        self.assertEqual(as_json["format"], "json")
        self.assertEqual(as_json["content"]["ref"], "REQ-001")
        self.assertEqual(as_json["content"]["cases"][0]["ref"], "TC-001")
        self.assertTrue(any(f["missing"] for f in as_json["content"]["files"]))
        self.assertEqual(as_json["content"]["checklist"][0], export.HANDOFF_CHECKLIST[0])
        # 既有入口保持不变
        prompt = self.api.build_prompt(self.login.id)
        self.assertIn("请为项目", prompt["content"])
        self.assertNotIn("回填清单", prompt["content"])

    def test_verify_item_pass_fail_and_runs(self):
        passed = self.api.save_item_verification(
            self.login.id, {"command": "python -c \"print('ok')\""}
        )
        self.assertTrue(passed["ok"])
        result = self.api.verify_item(self.login.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"], "passed")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("ok", result["output"])
        self.assertEqual(result["verification"]["last_result"], "passed")

        self.api.save_item_verification(self.login.id, {"command": "python -c \"import sys; sys.exit(3)\""})
        failed = self.api.verify_item(self.login.id)
        self.assertTrue(failed["ok"])
        self.assertEqual(failed["result"], "failed")
        self.assertEqual(failed["exit_code"], 3)

        runs = self.api.list_item_runs(self.login.id)
        self.assertEqual([r["kind"] for r in runs["runs"][:2]], ["verify", "verify"])
        self.assertEqual(runs["runs"][0]["result"], "failed")

    def test_verify_item_requires_command(self):
        result = self.api.verify_item(self.login.id)
        self.assertFalse(result["ok"])
        self.assertEqual(result["field"], "command")

    def test_verify_item_timeout_is_recorded(self):
        self.api.save_item_verification(self.login.id, {"command": "python -c 'print(1)'"})
        timeout = subprocess.TimeoutExpired(cmd="x", timeout=180, output="partial")
        with mock.patch("project_harness.bridge.subprocess.run", side_effect=timeout):
            result = self.api.verify_item(self.login.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"], "timeout")
        self.assertIn("已中止", result["output"])
        self.assertEqual(result["verification"]["last_result"], "timeout")

    def test_check_item_gate_lists_blockers(self):
        self.api.link_work_item_case(self.login.id, self.case.id)
        gate = self.api.check_item_gate(self.login.id)
        self.assertTrue(gate["ok"])
        self.assertTrue(gate["blocked"])
        self.assertEqual(gate["blockers"][0]["kind"], "case")
        self.assertEqual(gate["blockers"][0]["state"], "untested")

        # 用例通过 + 验收通过 → 放行
        plan = self.store.create_test_plan(self.blog.id, "回归")
        self.store.set_plan_cases(plan.id, [self.case.id])
        self.store.set_test_run(plan.id, self.case.id, "passed")
        self.api.save_item_verification(self.login.id, {"command": "python -c 'print(1)'"})
        self.api.verify_item(self.login.id)
        gate = self.api.check_item_gate(self.login.id)
        self.assertFalse(gate["blocked"])
        self.assertEqual(gate["blockers"], [])

    def test_build_handoff_without_links_still_works(self):
        result = self.api.build_handoff(self.login.id)
        self.assertTrue(result["ok"])
        self.assertIn("（暂无）", result["content"])


class PlanningApiTestCase(ApiTestCase):
    """P1：迭代、依赖关系与活动流端点。"""

    def test_iteration_crud(self):
        saved = self.api.save_iteration(self.blog.id, {
            "name": "Sprint 1", "kind": "iteration",
            "start_at": "2026-12-01", "end_at": "2026-12-14",
            "description": "首个迭代",
        })
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["created"])
        iteration = saved["iteration"]
        self.assertEqual(iteration["kind_label"], "迭代")
        self.assertEqual(iteration["description"], "首个迭代")
        listed = self.api.list_iterations(self.blog.id)
        self.assertEqual([it["id"] for it in listed["iterations"]], [iteration["id"]])
        # 修改
        updated = self.api.save_iteration(self.blog.id, {
            "id": iteration["id"], "name": "Sprint 1a", "description": "改过的备注",
        })
        self.assertFalse(updated["created"])
        self.assertEqual(updated["iteration"]["name"], "Sprint 1a")
        self.assertEqual(updated["iteration"]["description"], "改过的备注")
        # 重名
        dup = self.api.save_iteration(self.blog.id, {"name": "Sprint 1a"})
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["kind"], "duplicate")
        # 删除 → 工单归属清空
        item = self.store.create_work_item(self.blog.id, "进迭代", iteration_id=iteration["id"])
        self.api.delete_iteration(iteration["id"])
        self.assertEqual(self.store.get_work_item(item.id).iteration_id, "")
        self.assertEqual(self.api.list_iterations(self.blog.id)["iterations"], [])

    def test_iteration_description_survives_create_and_update(self):
        """回归：save_iteration 的字段白名单必须带上 description，创建/更新/部分更新都不能丢。

        曾经漏把 description 放进 ITERATION_FIELDS，导致创建和更新都被 _fields 静默过滤掉、
        备注永远是空——这个用例从库里重新读取，直接盯住这条透传链路。
        """
        created = self.api.save_iteration(self.blog.id, {
            "name": "带备注", "description": "这行备注不能被白名单丢掉",
        })
        self.assertTrue(created["ok"])
        iteration_id = created["iteration"]["id"]
        # 从库里重新读，确认真的落盘（而不是只停留在创建返回值里）
        stored = next(
            it for it in self.api.list_iterations(self.blog.id)["iterations"]
            if it["id"] == iteration_id
        )
        self.assertEqual(stored["description"], "这行备注不能被白名单丢掉")
        # 只改名称、不带 description：备注应原样保留，不被清空
        renamed = self.api.save_iteration(self.blog.id, {"id": iteration_id, "name": "改了名"})
        self.assertEqual(renamed["iteration"]["description"], "这行备注不能被白名单丢掉")
        # 只改备注、不带名称：名称保持不变，备注更新
        noted = self.api.save_iteration(self.blog.id, {"id": iteration_id, "description": "换一条备注"})
        self.assertEqual(noted["iteration"]["name"], "改了名")
        self.assertEqual(noted["iteration"]["description"], "换一条备注")

    def test_link_cycle_rejected(self):
        a = self.store.create_work_item(self.blog.id, "A")
        b = self.store.create_work_item(self.blog.id, "B")
        ok = self.api.save_item_link(self.blog.id, self.login.id, a.id, "blocks")
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["link"]["relation_label"], "阻塞")
        self.api.save_item_link(self.blog.id, a.id, b.id, "blocks")
        cycle = self.api.save_item_link(self.blog.id, b.id, self.login.id, "blocks")
        self.assertFalse(cycle["ok"])
        self.assertIn("REQ-001", cycle["error"])
        links = self.api.list_item_links(self.login.id)
        self.assertEqual(len(links["outgoing"]), 1)
        self.assertEqual(len(links["incoming"]), 0)
        self.api.delete_item_link(links["outgoing"][0]["id"])
        self.assertEqual(self.api.list_item_links(self.login.id)["outgoing"], [])

    def test_activities_are_recorded_and_readonly(self):
        self.api.set_work_item_status(self.login.id, "in_progress")
        result = self.api.list_activities(self.login.id)
        self.assertTrue(result["ok"])
        fields = [a["field"] for a in result["activities"]]
        self.assertIn("status", fields)
        entry = next(a for a in result["activities"] if a["field"] == "status")
        self.assertEqual((entry["before"], entry["after"]), ("todo", "in_progress"))
        self.assertEqual(entry["field_label"], "状态")
        # 端点白名单里没有编辑 / 删除活动流
        self.assertFalse(hasattr(self.api, "update_activity"))
        self.assertFalse(hasattr(self.api, "delete_activity"))

    def test_work_item_accepts_iteration_and_parent(self):
        it = self.store.create_iteration(self.blog.id, "Sprint 1")
        parent = self.store.create_work_item(self.blog.id, "父任务")
        saved = self.api.save_work_item(self.blog.id, {
            "title": "子任务", "iteration_id": it.id, "parent_id": parent.id,
        })
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["item"]["iteration_id"], it.id)
        self.assertEqual(saved["item"]["parent_id"], parent.id)


class ProjectStatusApiTestCase(ApiTestCase):
    """项目级状态配置的前端端点。"""

    def test_status_endpoints_round_trip(self):
        listed = self.api.list_project_statuses(self.blog.id)
        self.assertTrue(listed["ok"])
        self.assertEqual(
            [s["key"] for s in listed["statuses"]], ["todo", "in_progress", "done", "cancelled"]
        )
        self.assertEqual(listed["statuses"][0]["role_label"], "待开始")
        self.assertTrue(all(s["builtin"] for s in listed["statuses"]))

        created = self.api.save_project_status(
            self.blog.id, {"label": "待评审", "role": "in_progress"}
        )
        self.assertTrue(created["ok"])
        self.assertTrue(created["created"])
        custom = created["status"]
        self.assertTrue(custom["key"].startswith("s"))
        self.assertEqual(
            (custom["label"], custom["role"], custom["builtin"]), ("待评审", "in_progress", False)
        )
        self.assertEqual(len(created["statuses"]), 5)

        dup = self.api.save_project_status(self.blog.id, {"label": "待评审"})
        self.assertEqual((dup["ok"], dup["kind"], dup["field"]), (False, "duplicate", "label"))

        updated = self.api.save_project_status(
            self.blog.id, {"key": custom["key"], "label": "评审中", "role": "todo"}
        )
        self.assertTrue(updated["ok"])
        self.assertFalse(updated["created"])
        self.assertEqual(
            (updated["status"]["label"], updated["status"]["role"]), ("评审中", "todo")
        )

        builtin_role = self.api.save_project_status(
            self.blog.id, {"key": "in_progress", "role": "done"}
        )
        self.assertEqual(
            (builtin_role["ok"], builtin_role["kind"], builtin_role["field"]),
            (False, "validation", "role"),
        )

        keys = [s["key"] for s in updated["statuses"]]
        reordered = self.api.reorder_project_statuses(
            self.blog.id, [custom["key"]] + keys[:-1]
        )
        self.assertEqual(reordered["statuses"][0]["key"], custom["key"])
        bad_order = self.api.reorder_project_statuses(self.blog.id, keys[:-1])
        self.assertEqual((bad_order["ok"], bad_order["field"]), (False, "keys"))

        saved = self.api.save_work_item(
            self.blog.id, {"title": "评审工单", "status": custom["key"], "type": "requirement"}
        )
        self.assertTrue(saved["ok"])
        item = saved["item"]
        self.assertEqual((item["status_label"], item["status_role"]), ("评审中", "todo"))

        blocked = self.api.delete_project_status(self.blog.id, custom["key"])
        self.assertEqual(
            (blocked["ok"], blocked["kind"], blocked["field"]), (False, "validation", "key")
        )
        builtin_delete = self.api.delete_project_status(self.blog.id, "todo")
        self.assertEqual((builtin_delete["ok"], builtin_delete["field"]), (False, "key"))

        self.api.set_work_item_status(item["id"], "done")
        removed = self.api.delete_project_status(self.blog.id, custom["key"])
        self.assertTrue(removed["ok"])
        self.assertEqual(len(removed["statuses"]), 4)
        self.assertNotIn(custom["key"], [s["key"] for s in removed["statuses"]])

    def test_custom_status_roles_drive_counts_and_overview(self):
        custom = self.api.save_project_status(
            self.blog.id, {"label": "已验收", "role": "done"}
        )["status"]
        saved = self.api.save_work_item(
            self.blog.id, {"title": "验收通过", "status": custom["key"], "type": "requirement"}
        )
        self.assertTrue(saved["ok"])

        listed = self.api.list_work_items(self.blog.id)
        self.assertEqual(listed["statuses"][-1]["key"], custom["key"])
        self.assertEqual(listed["statuses"][-1]["role"], "done")
        self.assertEqual(listed["overall_stats"][custom["key"]], 1)
        self.assertEqual(listed["project"]["done"], 1)

        overview = self.api.projects_overview()["projects"][0]
        self.assertEqual((overview["total"], overview["done"], overview["open"]), (2, 1, 1))
        self.assertEqual(overview["percent"], 50)

        filtered = self.api.list_work_items(self.blog.id, status=custom["key"])
        self.assertEqual([r["title"] for r in filtered["items"]], ["验收通过"])
        invalid = self.api.list_work_items(self.blog.id, status="ghost")
        self.assertEqual(
            (invalid["ok"], invalid["kind"], invalid["field"]), (False, "validation", "status")
        )

    def test_export_project_uses_project_status_labels(self):
        custom = self.api.save_project_status(self.blog.id, {"label": "待评审"})["status"]
        self.api.save_work_item(
            self.blog.id, {"title": "评审工单", "status": custom["key"], "type": "requirement"}
        )
        document = self.api.export_project(self.blog.id)["content"]
        self.assertIn("待评审 1", document)
        self.assertIn("| REQ-002 | 评审工单 | 待评审 | 中 |", document)


class AutomationApiTestCase(unittest.TestCase):
    """自动化任务端点：校验映射、运行中保护、规则 B 警告确认、规则 A 手动兜底。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "api.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="window", start_scheduler=False)
        self.project = self.store.create_project("项目A")
        self.other = self.store.create_project("项目B")
        self.store.set_setting("zentao_connected", "1")

    def _data(self, **overrides):
        data = {"name": "每日同步", "type": "zentao_sync", "schedule_kind": "daily",
                "schedule_time": "09:30", "filter_zt_project": "12",
                "filter_zt_project_name": "禅道项目X"}
        data.update(overrides)
        return data

    def test_save_requires_verified_zentao_connection(self):
        self.store.set_setting("zentao_connected", "0")
        result = self.api.save_automation_task(self.project.id, self._data())
        self.assertEqual((result["ok"], result["kind"], result["field"]),
                         (False, "validation", "type"))

    def test_save_and_list_roundtrip(self):
        result = self.api.save_automation_task(self.project.id, self._data(voice_notify=1))
        self.assertTrue(result["ok"])
        self.assertEqual(result["task"]["voice_notify"], 1)
        listed = self.api.list_automation_tasks(self.project.id)
        self.assertEqual([t["name"] for t in listed["tasks"]], ["每日同步"])
        self.assertEqual(listed["running"], {})

    def test_validation_errors_carry_field(self):
        bad_name = self.api.save_automation_task(self.project.id, self._data(name=""))
        self.assertEqual((bad_name["kind"], bad_name["field"]), ("validation", "name"))
        self.api.save_automation_task(self.project.id, self._data())
        dup = self.api.save_automation_task(self.project.id, self._data())
        self.assertEqual((dup["ok"], dup["kind"], dup["field"]), (False, "duplicate", "name"))
        bad_schedule = self.api.save_automation_task(
            self.project.id, self._data(name="B", schedule_time="25:00"))
        self.assertEqual(bad_schedule["field"], "schedule")
        no_project = self.api.save_automation_task(
            self.project.id, self._data(name="C", filter_zt_project=""))
        self.assertEqual(no_project["field"], "filter_zt_project")

    def test_list_automation_tasks_unknown_project(self):
        result = self.api.list_automation_tasks("nobody")
        self.assertEqual((result["ok"], result["kind"]), (False, "not_found"))

    def test_rule_b_warning_blocks_save_until_confirmed(self):
        self.api.save_automation_task(self.project.id, self._data())
        warned = self.api.save_automation_task(self.other.id, self._data(name="B同步"))
        self.assertTrue(warned["ok"])
        self.assertEqual(warned["warning"]["kind"], "zt_project_shared")
        self.assertIn("项目A", warned["warning"]["message"])
        self.assertEqual(self.store.list_automation_tasks(self.other.id), [])  # 未落库
        confirmed = self.api.save_automation_task(
            self.other.id, self._data(name="B同步", confirmed=True))
        self.assertTrue(confirmed["ok"])
        self.assertEqual(len(self.store.list_automation_tasks(self.other.id)), 1)

    def test_rule_b_same_project_not_warned(self):
        self.api.save_automation_task(self.project.id, self._data())
        second = self.api.save_automation_task(self.project.id, self._data(name="第二个"))
        self.assertTrue(second["ok"])
        self.assertNotIn("warning", second)  # 同项目引用合法，不触发警告

    def test_rule_b_disabled_task_not_warned(self):
        task = self.api.save_automation_task(self.project.id, self._data())["task"]
        self.api.set_automation_task_enabled(task["id"], False)
        warned = self.api.save_automation_task(self.other.id, self._data(name="B同步"))
        self.assertNotIn("warning", warned)  # 对方任务停用中，不触发

    def test_enable_warning_and_confirmed_retry(self):
        task = self.api.save_automation_task(self.project.id, self._data())["task"]
        other_task = self.api.save_automation_task(
            self.other.id, self._data(name="B同步", confirmed=True))["task"]
        self.api.set_automation_task_enabled(other_task["id"], False)
        warned = self.api.set_automation_task_enabled(other_task["id"], True)
        self.assertEqual(warned["warning"]["kind"], "zt_project_shared")
        self.assertEqual(self.store.get_automation_task(other_task["id"]).enabled, 0)  # 未落库
        confirmed = self.api.set_automation_task_enabled(other_task["id"], True, confirmed=True)
        self.assertTrue(confirmed["ok"])
        self.assertEqual(confirmed["task"]["enabled"], 1)
        self.assertTrue(confirmed["task"]["next_run_at"])
        # 停用不触发警告
        disabled = self.api.set_automation_task_enabled(other_task["id"], False)
        self.assertNotIn("warning", disabled)
        self.assertEqual(disabled["task"]["next_run_at"], "")

    def test_running_task_rejects_save(self):
        import threading
        from project_harness.automation import Scheduler
        task = self.api.save_automation_task(self.project.id, self._data())["task"]
        scheduler = Scheduler(self.store, lambda: None, synchronous=True)
        self.api._scheduler = scheduler
        scheduler._current = {"task_id": task["id"], "stop_event": threading.Event()}
        result = self.api.save_automation_task(
            self.project.id, self._data(id=task["id"], name="改名"))
        self.assertEqual((result["ok"], result["kind"]), (False, "running"))
        busy = self.api.run_automation_task(task["id"])
        self.assertEqual(busy["kind"], "busy")
        self.assertEqual(self.api.stop_automation_run(task["id"]), {"ok": True})

    def test_run_now_executes_synchronously_with_fake_client(self):
        from project_harness.automation import Scheduler
        from tests.test_automation import FakeClient
        task = self.api.save_automation_task(self.project.id, self._data())["task"]
        self.api._scheduler = Scheduler(
            self.store, lambda: FakeClient(stories=[{"id": "1", "title": "需求一"}]),
            synchronous=True)
        result = self.api.run_automation_task(task["id"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["run"]["status"], "running")  # 返回时是 running 快照
        runs = self.api.list_automation_runs(task["id"])["runs"]
        self.assertEqual(runs[0]["status"], "success")
        self.assertEqual(runs[0]["created_count"], 1)
        self.assertEqual(len(self.store.list_work_items(self.project.id, "all")), 1)

    def test_delete_task_keeps_history(self):
        task = self.api.save_automation_task(self.project.id, self._data())["task"]
        run = self.store.create_automation_run(task["id"], self.project.id, task["name"], "manual")
        self.store.finish_automation_run(run.id, "success", {"created": 1})
        self.assertEqual(self.api.delete_automation_task(task["id"]), {"ok": True})
        runs = self.api.list_automation_runs(task["id"])["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["task_name"], "每日同步")

    def test_zentao_create_item_duplicate_guard(self):
        source = {"zt_project_id": "12", "zt_project_name": "X",
                  "object_type": "story", "object_id": "100", "object_title": "t"}
        first = self.api.zentao_create_item(self.project.id, {"title": "首次", "source": source})
        self.assertTrue(first["ok"])  # 首次创建行为不变
        again = self.api.zentao_create_item(self.project.id, {"title": "重复", "source": source})
        self.assertEqual((again["ok"], again["kind"]), (False, "duplicate"))
        cross = self.api.zentao_create_item(self.other.id, {"title": "跨项目", "source": source})
        self.assertEqual(cross["kind"], "duplicate")
        self.assertIn("项目A", cross["error"])
        self.assertIn("REQ-001", cross["error"])
        # 进回收站后允许重新创建
        self.store.delete_work_item(first["item"]["id"])
        recreated = self.api.zentao_create_item(self.other.id, {"title": "重建", "source": source})
        self.assertTrue(recreated["ok"])

    def test_automation_status_shape(self):
        result = self.api.automation_status(self.project.id)
        self.assertEqual(result, {"ok": True, "running": {}})
        missing = self.api.automation_status("nobody")
        self.assertEqual(missing["kind"], "not_found")



class CanvasApiTestCase(unittest.TestCase):
    """画布端点：管理、内容、导出与二进制另存为。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "proj"
        self.root.mkdir()
        self.store = Store(self.tmp / "canvas.db")
        self.addCleanup(self.store.close)
        self.dialogs = FakeDialogs()
        self.api = Api(self.store, mode="window")
        self.api._attach_dialogs(self.dialogs)
        self.project = self.store.create_project("画布项目", path=str(self.root))
        self.store.set_project_paths(self.project.id, [str(self.root)])
        self.item = self.store.create_work_item(self.project.id, "第一件事")
        created = self.api.create_canvas(self.project.id, "方案梳理")
        self.assertTrue(created["ok"], created)
        self.canvas_id = created["canvas"]["id"]

    def _add(self, kind, **kwargs):
        result = self.api.add_canvas_node(self.canvas_id, kind, **kwargs)
        self.assertTrue(result["ok"], result)
        return result["node"]

    def _canvas_file(self):
        row = self.api.list_canvases(self.project.id)["canvases"][0]
        return Path(row["storage_path"]) / ".pjm-harness" / "canvas" / row["filename"]

    def test_create_list_rename_delete(self):
        listed = self.api.list_canvases(self.project.id)
        self.assertEqual([row["name"] for row in listed["canvases"]], ["方案梳理"])
        self.assertFalse(listed["canvases"][0]["missing"])
        renamed = self.api.rename_canvas(self.canvas_id, "新名")
        self.assertEqual(renamed["canvas"]["name"], "新名")
        self.assertEqual(renamed["file_error"], "")
        duplicate = self.api.create_canvas(self.project.id, "新名")
        self.assertEqual(duplicate["kind"], "duplicate")
        deleted = self.api.delete_canvas(self.canvas_id)
        self.assertTrue(deleted["deleted"])
        self.assertTrue(deleted["file_removed"])
        self.assertEqual(self.api.list_canvases(self.project.id)["canvases"], [])

    def test_create_without_name_uses_default(self):
        created = self.api.create_canvas(self.project.id)
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["canvas"]["name"], "默认画布")
        again = self.api.create_canvas(self.project.id)
        self.assertEqual(again["canvas"]["name"], "默认画布 2")

    def test_open_annotations(self):
        node = self._add("item", ref_id=self.item.id)
        sticky = self._add("sticky", text="便利贴")
        self.assertEqual(node["summary"], "REQ-001 第一件事")
        self.assertFalse(node["broken"])
        self.assertEqual(sticky["summary"], "")
        self.store.delete_work_item(self.item.id)
        opened = self.api.open_canvas(self.canvas_id)
        self.assertEqual(opened["doc"]["nodes"][0]["summary"], "REQ-001 第一件事")
        self.assertTrue(opened["doc"]["nodes"][0]["broken"])
        case = self.store.create_test_case(self.project.id, "登录")
        case_node = self._add("case", ref_id=case.id)
        self.assertEqual(case_node["summary"], "TC-001 登录")
        self.store.delete_test_case(case.id)
        reopened = self.api.open_canvas(self.canvas_id)
        self.assertEqual(reopened["doc"]["nodes"][2]["summary"], "已删除的用例")
        self.assertTrue(reopened["doc"]["nodes"][2]["broken"])

    def test_image_audio_and_video_file_nodes_get_media_urls(self):
        # 图片节点带 thumb、音频 / 视频各带播放源（都是本机服务地址）；其它类型都不带
        png = self.root / "截图.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 24)
        mp3 = self.root / "录音.mp3"
        mp3.write_bytes(b"ID3" + b"0" * 24)
        movie = self.root / "演示.mp4"
        movie.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 24)
        note = self.root / "说明.md"
        note.write_text("x", encoding="utf-8")
        image = self.api.save_project_file(self.project.id, str(png), "设计稿/截图.png")["file"]
        sound = self.api.save_project_file(self.project.id, str(mp3), "录音.mp3")["file"]
        video = self.api.save_project_file(self.project.id, str(movie), "演示.mp4")["file"]
        text = self.api.save_project_file(self.project.id, str(note), "说明.md")["file"]
        node = self._add("file", ref_id=image["id"])
        self.assertEqual(node["file_kind"], "image")
        self.assertEqual(node["thumb"], "/media/" + image["id"])
        self.assertEqual(node["audio"], "")
        self.assertNotIn(str(self.root), node["thumb"])
        track = self._add("file", ref_id=sound["id"])
        self.assertEqual(track["file_kind"], "audio")
        self.assertEqual(track["audio"], "/media/" + sound["id"])
        self.assertEqual(track["thumb"], "")
        self.assertEqual(track["video"], "")
        clip = self._add("file", ref_id=video["id"])
        self.assertEqual(clip["file_kind"], "video")
        self.assertEqual(clip["video"], "/media/" + video["id"])
        self.assertEqual((clip["thumb"], clip["audio"]), ("", ""))
        other = self._add("file", ref_id=text["id"])
        self.assertEqual(other["file_kind"], "document")
        self.assertEqual((other["thumb"], other["audio"], other["video"]), ("", "", ""))

    def test_item_node_color_follows_type(self):
        """工单节点按类型的配置色着色：颜色只在读取时派生，不写进画布文件。"""
        node = self._add("item", ref_id=self.item.id)
        requirement = next(t for t in self.store.list_item_types() if t.key == "requirement")
        self.assertEqual(node["color"], requirement.color)
        self.store.update_item_type("requirement", color="#db2777")
        reopened = self.api.open_canvas(self.canvas_id)
        self.assertEqual(reopened["doc"]["nodes"][0]["color"], "#db2777")
        stored = json.loads(self._canvas_file().read_text(encoding="utf-8"))
        self.assertEqual(stored["nodes"][0].get("color", ""), "")
        sticky = self._add("sticky", text="便利贴", color="yellow")
        self.assertEqual(sticky["color"], "yellow")

    def test_autodraw_fills_canvas_from_items(self):
        """自动画图：补上没上画布的工单与关联用例，把关系画成带标签的连线，重复调用不再加东西。"""
        bug = self.store.create_work_item(self.project.id, "缺陷一件", type="bug")
        self.store.create_item_link(self.project.id, self.item.id, bug.id, "blocks")
        case = self.store.create_test_case(self.project.id, "登录能过")
        self.store.link_work_item_case(self.item.id, case.id)
        # 没挂在任何工单上的用例不该跟着上画布
        self.store.create_test_case(self.project.id, "没人用的用例")
        result = self.api.autodraw_canvas(self.canvas_id)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["added_nodes"], 3)
        self.assertEqual(result["added_edges"], 2)
        self.assertEqual(result["skipped_edges"], 0)
        nodes = result["doc"]["nodes"]
        self.assertEqual([node["summary"] for node in nodes],
                         ["REQ-001 第一件事", "BUG-001 缺陷一件",
                          "TC-001 登录能过"])
        labels = sorted(edge["label"] for edge in result["doc"]["edges"])
        self.assertEqual(labels, ["用例", "阻塞"])
        again = self.api.autodraw_canvas(self.canvas_id)
        self.assertEqual((again["added_nodes"], again["added_edges"]), (0, 0))

    def test_open_missing_and_corrupt(self):
        path = self._canvas_file()
        path.rename(path.with_name("gone.bak"))
        self.assertEqual(self.api.open_canvas(self.canvas_id)["kind"], "missing")
        path.write_text("{oops", encoding="utf-8")
        corrupt = self.api.open_canvas(self.canvas_id)
        self.assertEqual(corrupt["kind"], "corrupt")
        self.assertIn("JSON", corrupt["error"])
        self.assertEqual(self.api.save_canvas_view(self.canvas_id, 1.0, 0.0, 0.0)["kind"], "corrupt")

    def test_node_validation(self):
        other = self.store.create_project("别的", path=str(self.tmp / "other"))
        self.store.set_project_paths(other.id, [str(self.tmp / "other")])
        foreign = self.store.create_work_item(other.id, "别人家的")
        result = self.api.add_canvas_node(self.canvas_id, "item", ref_id=foreign.id)
        self.assertEqual((result["kind"], result["field"]), ("validation", "ref_id"))
        bad_kind = self.api.add_canvas_node(self.canvas_id, "note")
        self.assertEqual(bad_kind["field"], "kind")

    def test_edge_and_update(self):
        a = self._add("sticky", text="a")
        b = self._add("sticky", text="b")
        edge = self.api.add_canvas_edge(self.canvas_id, a["id"], b["id"])["edge"]
        self.assertEqual(edge["from_id"], a["id"])
        duplicate = self.api.add_canvas_edge(self.canvas_id, a["id"], b["id"])
        self.assertEqual((duplicate["kind"], duplicate["field"]), ("validation", "to_id"))
        self.assertEqual(self.api.add_canvas_edge(self.canvas_id, b["id"], a["id"])["kind"], "cycle")
        moved = self.api.update_canvas_node(self.canvas_id, a["id"], {"x": 5, "y": 6})
        self.assertEqual((moved["node"]["x"], moved["node"]["y"]), (5.0, 6.0))
        self.assertEqual(self.api.update_canvas_node(self.canvas_id, a["id"], {"kind": "item"})["field"], "kind")
        self.assertEqual(self.api.update_canvas_node(self.canvas_id, a["id"], {"x": "left"})["field"], "x")
        self.assertEqual(self.api.delete_canvas_edge(self.canvas_id, edge["id"]),
                         {"ok": True, "deleted": True})
        self.assertEqual(self.api.delete_canvas_edge(self.canvas_id, edge["id"])["kind"], "not_found")
        again = self.api.add_canvas_edge(self.canvas_id, a["id"], b["id"])["edge"]
        removed = self.api.delete_canvas_node(self.canvas_id, b["id"])
        self.assertEqual(removed["edges_removed"], 1)
        self.assertNotEqual(again["id"], edge["id"])

    def test_export(self):
        item_node = self._add("item", ref_id=self.item.id)
        long_text = "便" * 150
        sticky = self._add("sticky", text=long_text)
        edge = self.api.add_canvas_edge(self.canvas_id, item_node["id"], sticky["id"])["edge"]
        self.api.set_canvas_edge_label(self.canvas_id, edge["id"], "先做这个")
        self._add("sticky", text="孤立")
        empty_id = self.api.create_canvas(self.project.id, "空的")["canvas"]["id"]
        self.assertEqual(self.api.export_canvas(empty_id, "nope")["kind"], "empty")
        result = self.api.export_canvas(self.canvas_id, item_node["id"])
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["exported"], result["skipped"]), (2, 1))
        self.assertEqual(result["filename"], "方案梳理.xmind")
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(result["content_base64"])))
        content = json.loads(archive.read("content.json"))
        root = content[0]["rootTopic"]
        self.assertEqual(root["title"], "REQ-001 第一件事")
        child = root["children"]["attached"][0]
        self.assertEqual(child["title"], "便" * 100)
        # 连线标签进子主题备注，导出不丢
        self.assertEqual(child["notes"]["plain"]["content"], "先做这个")
        self.assertEqual(self.api.export_canvas(self.canvas_id, "nope")["field"], "root_id")
        self.store.delete_work_item(self.item.id)
        after = self.api.export_canvas(self.canvas_id, item_node["id"])
        again = json.loads(zipfile.ZipFile(io.BytesIO(base64.b64decode(after["content_base64"]))).read("content.json"))
        self.assertEqual(again[0]["rootTopic"]["title"], "REQ-001 第一件事（已删除）")

    def test_edge_label(self):
        a = self._add("sticky", text="a")
        b = self._add("sticky", text="b")
        edge = self.api.add_canvas_edge(self.canvas_id, a["id"], b["id"])["edge"]
        labelled = self.api.set_canvas_edge_label(self.canvas_id, edge["id"], "先做这个")
        self.assertEqual(labelled["edge"]["label"], "先做这个")
        self.assertEqual(self.api.open_canvas(self.canvas_id)["doc"]["edges"][0]["label"], "先做这个")
        self.assertEqual(self.api.set_canvas_edge_label(self.canvas_id, edge["id"], "x" * 31)["field"], "label")
        self.assertEqual(self.api.set_canvas_edge_label(self.canvas_id, "missing", "x")["kind"], "not_found")
        cleared = self.api.set_canvas_edge_label(self.canvas_id, edge["id"], "")
        self.assertEqual(cleared["edge"]["label"], "")

    def test_relocate(self):
        moved = self.tmp / "moved"
        moved.mkdir()
        self.store.set_project_paths(self.project.id, [str(self.root), str(moved)])
        row = self.api.list_canvases(self.project.id)["canvases"][0]
        src = self.root / ".pjm-harness" / "canvas" / row["filename"]
        dst = moved / ".pjm-harness" / "canvas" / row["filename"]
        dst.parent.mkdir(parents=True)
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        relocated = self.api.relocate_canvas(self.canvas_id, str(moved))
        self.assertEqual(relocated["canvas"]["storage_path"], str(moved))
        self.assertFalse(relocated["canvas"]["missing"])
        self.assertEqual(self.api.relocate_canvas(self.canvas_id, str(self.tmp))["field"], "storage_path")

    def test_save_bytes(self):
        payload = base64.b64encode(b"PK\x03\x04fake").decode("ascii")
        saved = self.api.save_bytes("画布.xmind", payload)
        self.assertTrue(saved["ok"], saved)
        self.assertTrue(saved["saved"])
        self.assertEqual(self.dialogs.saved_bytes[0][0], "画布.xmind")
        self.assertEqual(self.dialogs.saved_bytes[0][1], b"PK\x03\x04fake")
        self.assertEqual(self.dialogs.saved_bytes[0][2], bridge.XMIND_FILTER)
        self.assertEqual(self.api.save_bytes("x", "!!!!")["kind"], "validation")
        self.assertEqual(self.api.save_bytes("x", payload, "pdf")["field"], "file_type")
        with mock.patch("project_harness.bridge._SAVE_BYTES_LIMIT", 2):
            self.assertEqual(self.api.save_bytes("x", payload)["kind"], "validation")

    def test_save_bytes_unsupported_without_dialogs(self):
        api = Api(self.store, mode="serve")
        self.assertEqual(api.save_bytes("x", ""), {"ok": False, "unsupported": True})

class FakeCodingSession:
    """脚本化 PTY 会话，供 bridge 的任务端点测试注入。"""

    def __init__(self, pid=5000):
        self.pid = pid
        self.exit_code = None
        self.writes = []
        self.resized = []
        self.closed = False
        self.interrupts = 0
        self._pending = []
        self._alive = True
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


class CodingTaskApiTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "api.db")
        self.addCleanup(self.store.close)
        self.ws = self.tmp / "work"
        self.ws.mkdir()
        self.project = self.store.create_project("编码项目", path=str(self.ws))
        self.item = self.store.create_work_item(self.project.id, "实现搜索")
        self.api = Api(self.store, mode="window", start_scheduler=False)
        self.sessions = []
        self.manager = bridge.coding_tasks.CodingTaskManager(
            self.store, spawn=self.fake_spawn, resolve=self.fake_resolve, autostart=False,
        )
        self.api._coding = self.manager

    def fake_spawn(self, argv, cwd):
        session = FakeCodingSession(pid=6000 + len(self.sessions))
        self.sessions.append(session)
        return session

    def fake_resolve(self, tool_key, prompt):
        if tool_key != "opencode":
            return {"ok": False, "error": "未知的 AI 开发工具", "kind": "validation"}
        if not str(prompt or "").strip():
            return {"ok": False, "error": "提示词是空的，没法启动", "kind": "validation"}
        return {"ok": True, "exe": "opencode", "argv": ["opencode", "--prompt", prompt]}

    def test_start_log_minimize_attach_cancel_delete(self):
        started = self.api.start_coding_task(self.item.id, "opencode", "写搜索")
        self.assertTrue(started["ok"], started)
        task = started["task"]
        self.assertEqual(task["status"], "running")
        self.assertEqual(task["view_mode"], "window")
        self.assertEqual(task["prompt"], "写搜索")
        self.assertEqual(task["attempt"], 1)
        self.assertEqual(task["status_label"], "执行中")
        self.assertTrue(task["active"])

        duplicate = self.api.start_coding_task(self.item.id, "opencode", "再来一次")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["kind"], "active")
        self.assertEqual(duplicate["task_id"], task["id"])

        session = self.sessions[0]
        session.feed("hello ")
        self.manager.tick()
        log = self.api.get_coding_task_log(task["id"], 0)
        self.assertTrue(log["ok"])
        self.assertEqual(log["data"], "hello ")
        self.assertEqual(log["cursor"], 6)
        self.assertEqual(log["task"]["id"], task["id"])
        self.assertTrue(log["alive"])
        self.assertEqual(log["task"]["agent_session_id"], "")
        self.assertIsNone(log["agent_progress"])
        session.feed("world")
        self.manager.tick()
        more = self.api.get_coding_task_log(task["id"], log["cursor"])
        self.assertEqual(more["data"], "world")

        # 绑定 AtomCode 原生会话后字段可序列化；目录里没有对应文件时 agent_progress 安全为 None
        sid = "11111111-1111-4111-8111-111111111111"
        self.store.update_coding_task(task["id"], agent_session_id=sid)
        bound_log = self.api.get_coding_task_log(task["id"], 0)
        self.assertEqual(bound_log["task"]["agent_session_id"], sid)
        self.assertIsNone(bound_log["agent_progress"])

        minimized = self.api.minimize_coding_task(task["id"])
        self.assertEqual(minimized["task"]["view_mode"], "minimized")
        self.assertEqual(minimized["task"]["status"], "running")
        attached = self.api.attach_coding_task(task["id"])
        self.assertEqual(attached["task"]["view_mode"], "window")
        self.assertEqual(self.api.attach_coding_task("nope")["kind"], "not_found")

        self.assertTrue(self.api.write_coding_task(task["id"], "y\r")["ok"])
        self.assertTrue(self.api.resize_coding_task(task["id"], 100, 30)["ok"])
        self.assertEqual(session.writes[-1], "y\r")
        self.assertEqual(session.resized[-1], (100, 30))

        cancel = self.api.cancel_coding_task(task["id"])
        self.assertTrue(cancel["ok"])
        self.assertTrue(cancel["cancelling"])
        self.assertEqual(session.interrupts, 1)
        self.assertEqual(self.api.delete_coding_task(task["id"])["kind"], "validation")

        session.finish(0)
        self.manager.tick()
        listed = self.api.list_coding_tasks(item_id=self.item.id)
        self.assertEqual(listed["tasks"][0]["status"], "cancelled")
        self.assertEqual(listed["tasks"][0]["exit_code"], 0)
        self.assertIn("实现搜索", listed["tasks"][0]["item_label"])
        self.assertTrue(self.api.delete_coding_task(task["id"])["ok"])
        self.assertEqual(self.api.list_coding_tasks(item_id=self.item.id)["tasks"], [])
        self.assertEqual(self.api.delete_coding_task(task["id"])["kind"], "not_found")

        # 终态后可以重跑（历史已删，attempt 从 1 重新计）；正常退出记 succeeded
        again = self.api.start_coding_task(self.item.id, "opencode", "再跑一次")
        self.assertTrue(again["ok"], again)
        self.assertEqual(again["task"]["attempt"], 1)
        self.sessions[1].finish(0)
        self.manager.tick()
        listed = self.api.list_coding_tasks(item_id=self.item.id)
        self.assertEqual(listed["tasks"][0]["status"], "succeeded")
        self.assertEqual(listed["tasks"][0]["exit_code"], 0)

    def test_same_folder_queues_and_list_shows_position(self):
        other = self.store.create_work_item(self.project.id, "另一个")
        first = self.api.start_coding_task(self.item.id, "opencode", "先跑")
        self.assertEqual(first["task"]["status"], "running")
        second = self.api.start_coding_task(other.id, "opencode", "排队", str(self.ws))
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["queued"])
        self.assertEqual(second["task"]["status"], "queued")
        self.assertEqual(second["task"]["queue_position"], 1)
        queued = self.api.list_coding_tasks(active_only=True)
        self.assertEqual(
            [(row["id"], row.get("queue_position")) for row in queued["tasks"]],
            [(second["task"]["id"], 1), (first["task"]["id"], None)],
        )
        log = self.api.get_coding_task_log(second["task"]["id"], 0)
        self.assertEqual(log["task"]["queue_position"], 1)
        self.assertEqual(log["data"], "")
        cancelled = self.api.cancel_coding_task(second["task"]["id"])
        self.assertEqual(cancelled["task"]["status"], "cancelled")
        self.assertEqual(
            self.api.list_coding_tasks(active_only=True)["tasks"][0]["id"], first["task"]["id"]
        )

    def test_start_validates_project_path_and_unknown_tool(self):
        project = self.store.create_project("无目录")
        item = self.store.create_work_item(project.id, "x")
        missing = self.api.start_coding_task(item.id, "opencode", "hi")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["kind"], "info")
        bad = self.api.start_coding_task(self.item.id, "not-a-tool", "hi")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["kind"], "validation")
        self.assertEqual(self.store.list_coding_tasks(), [])

    def test_startup_reconciles_leftover_active_tasks(self):
        leftover = self.store.create_coding_task(
            self.item.id, self.project.id, "opencode", "上次的",
            workspace_path=str(self.ws), status="running",
        )
        fresh = Api(self.store, mode="window", start_scheduler=False)
        try:
            reconciled = self.store.get_coding_task(leftover.id)
            self.assertEqual(reconciled.status, "lost")
            self.assertIn("应用退出", reconciled.error)
            self.assertTrue(reconciled.finished_at)
        finally:
            fresh._shutdown()

    def test_check_item_gate_flags_active_coding_task(self):
        gate = self.api.check_item_gate(self.item.id)
        self.assertTrue(gate["ok"])
        self.assertFalse(gate["blocked"])
        self.assertEqual(gate["blockers"], [])

        started = self.api.start_coding_task(self.item.id, "opencode", "写搜索")
        self.assertTrue(started["ok"], started)
        gate = self.api.check_item_gate(self.item.id)
        self.assertTrue(gate["blocked"])
        self.assertEqual(len(gate["blockers"]), 1)
        blocker = gate["blockers"][0]
        self.assertEqual(blocker["kind"], "coding_task")
        self.assertEqual(blocker["task_id"], started["task"]["id"])
        self.assertEqual(blocker["state"], "running")
        self.assertEqual(blocker["state_label"], "执行中")
        self.assertIn("opencode", blocker["title"])

        # 排队中的任务同样算活跃，不能标记完成
        other = self.store.create_work_item(self.project.id, "抢同一个目录")
        queued = self.api.start_coding_task(other.id, "opencode", "排队", str(self.ws))
        self.assertEqual(queued["task"]["status"], "queued")
        other_gate = self.api.check_item_gate(other.id)
        self.assertEqual(other_gate["blockers"][0]["state"], "queued")
        self.assertEqual(other_gate["blockers"][0]["state_label"], "排队中")

        # 前一任务结束 → 排队任务被唤起；全部终态后门禁放行
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(self.store.get_coding_task(queued["task"]["id"]).status, "running")
        self.api.cancel_coding_task(queued["task"]["id"])
        settled_gate = self.api.check_item_gate(self.item.id)
        self.assertFalse(settled_gate["blocked"])
        self.assertEqual(settled_gate["blockers"], [])

    def test_auto_verify_runs_only_when_enabled_and_task_succeeded(self):
        """可选项：工单勾选后在编码任务成功的目录里自动跑验收；未勾选 / 失败不触发。"""
        self.manager.on_task_succeeded = self.api._on_coding_task_succeeded
        cmd = (
            f'"{sys.executable}" -c '
            '"import pathlib; pathlib.Path(\'verified.txt\').write_text(\'ok\')"'
        )
        saved = self.api.save_item_verification(
            self.item.id, {"command": cmd, "auto_run": True}
        )
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["verification"]["auto_run"])
        self.assertFalse(saved["verification"]["last_result"])

        started = self.api.start_coding_task(self.item.id, "opencode", "写搜索")
        self.assertTrue(started["ok"], started)
        self.sessions[0].finish(0)
        self.manager.tick()

        # 回调在独立线程执行，等待运行记录出现
        runs = []
        for _ in range(60):
            runs = self.api.list_item_runs(self.item.id)["runs"]
            if any(run["trigger"] == "auto" for run in runs):
                break
            time.sleep(0.05)
        auto_runs = [run for run in runs if run["trigger"] == "auto"]
        self.assertEqual(len(auto_runs), 1, runs)
        self.assertEqual(auto_runs[0]["result"], "passed")
        self.assertTrue((self.ws / "verified.txt").is_file(), "验收命令应在任务工作区里执行")
        self.assertEqual(
            self.api.get_item_verification(self.item.id)["verification"]["last_result"],
            "passed",
        )

        # 未勾选自动执行的工单：任务成功后不触发
        quiet = self.store.create_work_item(self.project.id, "不自动验收")
        self.api.save_item_verification(quiet.id, {"command": cmd, "auto_run": False})
        s = self.api.start_coding_task(quiet.id, "opencode", "再写")
        self.assertTrue(s["ok"], s)
        self.sessions[1].finish(0)
        self.manager.tick()
        time.sleep(0.3)
        self.assertEqual(self.api.list_item_runs(quiet.id)["runs"], [])

        # 手动执行仍记作 manual
        manual = self.api.verify_item(self.item.id)
        self.assertTrue(manual["ok"], manual)
        self.assertEqual(manual["run"]["trigger"], "manual")

    def test_coding_max_running_setting_controls_concurrency(self):
        """并发上限做成设置项：默认 2，改设置立刻生效，越界会被拒绝。"""
        # 没设过就是默认值，settings 里不出现这一项（只存偏离默认的那一档）
        self.assertNotIn("coding_max_running", self.api.get_settings()["settings"])
        self.assertEqual(self.manager.max_running, 2)

        # 调到 1：第二个任务（不同文件夹）只能排队
        saved = self.api.save_setting("coding_max_running", "1")
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(saved["settings"]["coding_max_running"], "1")
        self.assertEqual(self.manager.max_running, 1)

        first = self.api.start_coding_task(self.item.id, "opencode", "写搜索")
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["task"]["status"], "running")
        other = self.store.create_work_item(self.project.id, "第二个任务")
        second = self.api.start_coding_task(other.id, "opencode", "写别的")
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["queued"])
        self.assertEqual(second["task"]["status"], "queued")

        # 调到 2：空出位置后排队的那条接上
        self.api.save_setting("coding_max_running", "2")
        self.assertEqual(self.manager.max_running, 2)
        self.sessions[0].finish(0)
        self.manager.tick()
        self.assertEqual(
            self.store.get_coding_task(second["task"]["id"]).status, "running"
        )

        # 越界与非法值直接拒绝，库里原来的值不变
        for bad in ("9", "0", "abc", "-1"):
            result = self.api.save_setting("coding_max_running", bad)
            self.assertFalse(result["ok"], bad)
            self.assertEqual(result["field"], "coding_max_running")
        self.assertEqual(self.manager.max_running, 2)

        # 清空＝恢复默认（库里不再有这一项）
        cleared = self.api.save_setting("coding_max_running", "")
        self.assertTrue(cleared["ok"], cleared)
        self.assertNotIn("coding_max_running", cleared["settings"])
        self.assertEqual(self.manager.max_running, 2)


if __name__ == "__main__":
    unittest.main()
