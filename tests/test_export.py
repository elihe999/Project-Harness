#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出文本的单元测试：Markdown 文档与提示词的结构、随工单类型变化的措辞。"""
import unittest

from project_harness.export import (
    handoff_json,
    handoff_markdown,
    item_markdown,
    item_prompt,
    project_markdown,
    render_prompt,
    test_case_markdown,
    test_cases_markdown,
    test_plan_markdown,
)
# test_case_markdown / test_cases_markdown / test_plan_markdown 是 export 里 test_ 前缀的
# 业务函数（导出用例 / 计划的 Markdown），不是测试用例。pytest 会把导入到本模块的同名函数
# 当作测试收集并报“缺 fixture”，这里显式标成非测试（不影响测试方法内部的正常调用）。
test_case_markdown.__test__ = False
test_cases_markdown.__test__ = False
test_plan_markdown.__test__ = False
from project_harness.models import (
    ItemType,
    Project,
    StatusDef,
    TestCase,
    TestPlan,
    TestRun,
    TestStep,
    WorkItem,
)

REQUIREMENT = ItemType(
    key="requirement", name="需求", prefix="REQ",
    detail_title="需求描述", extra_title="验收标准", builtin=True, position=0,
)
BUG = ItemType(
    key="bug", name="缺陷", prefix="BUG",
    detail_title="缺陷描述", extra_title="期望结果",
    builtin=True, position=1,
)
SUPPORT = ItemType(
    key="c1", name="技术支持", prefix="SUP",
    detail_title="问题描述", extra_title="处理结果",
)


def make_project(**over):
    fields = {
        "id": "p1", "name": "博客系统", "description": "个人博客", "status": "active",
        "path": "D:/code/blog",
        "created_at": "2026-12-01 10:00:00", "updated_at": "2026-12-02 09:30:00",
    }
    fields.update(over)
    return Project(**fields)


def make_item(number=1, item_type=REQUIREMENT, **over):
    fields = {
        "id": f"i{number}", "project_id": "p1", "number": number, "title": "用户登录",
        "description": "邮箱和密码登录", "outcome": "能进入首页",
        "status": "todo", "priority": "high",
        "created_at": "2026-12-01 10:00:00", "updated_at": "2026-12-02 09:30:00",
        "type": item_type.key, "item_type": item_type,
    }
    fields.update(over)
    return WorkItem(**fields)


class ItemMarkdownTestCase(unittest.TestCase):
    def test_requirement_document(self):
        text = item_markdown(make_project(), make_item())
        self.assertTrue(text.startswith("# REQ-001 用户登录\n"))
        self.assertIn("> 项目：博客系统　|　类型：需求　|　状态：待开始　|　优先级：高", text)
        self.assertIn("> 创建：2026-12-01 10:00:00　|　更新：2026-12-02 09:30:00", text)
        self.assertIn("## 需求描述\n\n邮箱和密码登录", text)
        self.assertIn("## 验收标准\n\n能进入首页", text)
        self.assertTrue(text.endswith("\n"))

    def test_empty_bodies_say_so(self):
        text = item_markdown(make_project(), make_item(description="", outcome=""))
        self.assertEqual(text.count("（暂无）"), 2)

    def test_dates_appear_as_a_schedule_line(self):
        text = item_markdown(
            make_project(), make_item(start_at="2026-12-05", end_at="2026-12-20")
        )
        self.assertIn("> 开始：2026-12-05　|　结束：2026-12-20", text)

    def test_no_dates_means_no_schedule_line(self):
        self.assertNotIn("开始：", item_markdown(make_project(), make_item()))

    def test_bug_document_uses_bug_wording(self):
        item = make_item(number=2, item_type=BUG, status="in_progress")
        text = item_markdown(make_project(), item)
        self.assertTrue(text.startswith("# BUG-002 用户登录\n"))
        self.assertIn("类型：缺陷　|　状态：进行中", text)
        self.assertIn("## 缺陷描述", text)
        self.assertIn("## 期望结果", text)

    def test_custom_type_document_uses_its_own_titles(self):
        item = make_item(number=1, item_type=SUPPORT, status="in_progress")
        text = item_markdown(make_project(), item)
        self.assertTrue(text.startswith("# SUP-001 用户登录\n"))
        self.assertIn("类型：技术支持　|　状态：进行中", text)
        self.assertIn("## 问题描述", text)
        self.assertIn("## 处理结果", text)


class ProjectMarkdownTestCase(unittest.TestCase):
    def test_empty_project(self):
        self.assertEqual(
            project_markdown(make_project(description=""), []),
            "# 博客系统 · 工单文档\n"
            "\n"
            "> 状态：进行中　|　创建：2026-12-01 10:00:00　|　更新：2026-12-02 09:30:00\n"
            ">\n"
            "> 暂无工单\n",
        )

    def test_overview_then_table_then_details(self):
        items = [
            make_item(number=1),
            make_item(
                number=2, title="文章分页", description="", outcome="",
                status="in_progress", priority="medium",
            ),
        ]
        text = project_markdown(
            make_project(),
            [(REQUIREMENT, items, {"todo": 1, "in_progress": 1, "done": 0, "cancelled": 0})],
        )
        self.assertTrue(text.startswith("# 博客系统 · 工单文档\n"))
        self.assertIn(
            "> 需求共 2 条　|　待开始 1　|　进行中 1　|　已完成 0　|　已取消 0", text
        )
        self.assertIn("个人博客", text)
        self.assertIn("## 需求清单", text)
        self.assertIn(
            "| 编号 | 需求 | 状态 | 优先级 |\n| --- | --- | --- | --- |", text
        )
        self.assertIn("| REQ-001 | 用户登录 | 待开始 | 高 |", text)
        self.assertIn("| REQ-002 | 文章分页 | 进行中 | 中 |", text)
        self.assertIn("## 需求详情", text)
        self.assertIn("### REQ-001 用户登录", text)
        self.assertIn("### REQ-002 文章分页", text)
        # 清单在前、详情在后
        self.assertLess(text.index("## 需求清单"), text.index("## 需求详情"))

    def test_each_type_gets_its_own_list_and_detail(self):
        requirement = make_item(number=1)
        bug = make_item(number=1, item_type=BUG, title="登录后白屏")
        support = make_item(number=3, item_type=SUPPORT, title="导出失败")
        text = project_markdown(make_project(), [
            (REQUIREMENT, [requirement], {"todo": 1}),
            (BUG, [bug], {"todo": 1}),
            (SUPPORT, [support], {"todo": 1}),
        ])
        for heading in ("## 需求清单", "## 缺陷清单", "## 技术支持清单"):
            self.assertIn(heading, text)
        self.assertIn("> 需求共 1 条", text)
        self.assertIn("> 技术支持共 1 条", text)
        self.assertIn("| BUG-001 | 登录后白屏 | 待开始 | 高 |", text)
        self.assertIn("| SUP-003 | 导出失败 | 待开始 | 高 |", text)
        self.assertIn("### SUP-003 导出失败", text)
        self.assertIn("**问题描述**", text)
        self.assertIn("**处理结果**", text)
        # 三张表格都排在所有详情前面
        self.assertLess(text.index("## 技术支持清单"), text.index("## 需求详情"))

    def test_a_type_without_items_still_gets_an_empty_table(self):
        text = project_markdown(make_project(), [(REQUIREMENT, [], {"todo": 0})])
        self.assertIn("> 需求共 0 条　|　待开始 0", text)
        self.assertIn("| 编号 | 需求 | 状态 | 优先级 |", text)
        self.assertNotIn("| REQ-", text)

    def test_table_cells_are_flattened_and_pipes_escaped(self):
        item = make_item(title="标题|带竖线", description="多行\n描述")
        text = project_markdown(make_project(), [(REQUIREMENT, [item], {"todo": 1})])
        self.assertIn("| REQ-001 | 标题\\|带竖线 | 待开始 | 高 |", text)
        # 正文里的换行原样保留
        self.assertIn("多行\n描述", text)

    def test_summary_follows_project_status_configuration(self):
        statuses = [
            StatusDef(key="todo", label="待开始", role="todo", position=0, builtin=True),
            StatusDef(key="in_progress", label="处理中", role="in_progress", position=1, builtin=True),
            StatusDef(key="done", label="已完成", role="done", position=2, builtin=True),
            StatusDef(key="cancelled", label="已取消", role="cancelled", position=3, builtin=True),
            StatusDef(key="sabc123", label="待评审", role="todo", position=4),
        ]
        item = make_item(status="sabc123", status_label="待评审", status_role="todo")
        text = project_markdown(
            make_project(),
            [(REQUIREMENT, [item], {"todo": 0, "in_progress": 0, "done": 0, "cancelled": 0, "sabc123": 1})],
            statuses,
        )
        self.assertIn(
            "> 需求共 1 条　|　待开始 0　|　处理中 0　|　已完成 0　|　已取消 0　|　待评审 1",
            text,
        )
        self.assertIn("| REQ-001 | 用户登录 | 待评审 | 高 |", text)


class ItemPromptTestCase(unittest.TestCase):
    def test_requirement_prompt(self):
        text = item_prompt(make_project(), make_item())
        self.assertTrue(text.startswith("请为项目「博客系统」实现以下需求。\n"))
        self.assertIn("## REQ-001：用户登录", text)
        self.assertIn("优先级：高", text)
        self.assertIn("### 需求描述\n\n邮箱和密码登录", text)
        self.assertIn("### 验收标准\n\n能进入首页", text)
        self.assertIn("### 工作方式", text)
        self.assertIn("逐条核对验收标准", text)
        self.assertTrue(text.endswith("\n"))

    def test_bug_prompt(self):
        item = make_item(item_type=BUG, title="登录后白屏")
        text = item_prompt(make_project(), item)
        self.assertTrue(text.startswith("请修复项目「博客系统」的以下缺陷。\n"))
        self.assertIn("## BUG-001：登录后白屏", text)
        self.assertIn("### 期望结果", text)
        self.assertIn("说明怎样验证已经修复", text)

    def test_custom_type_prompt_falls_back_to_generic_wording(self):
        item = make_item(item_type=SUPPORT, status="in_progress")
        text = item_prompt(make_project(), item)
        self.assertTrue(text.startswith("请处理项目「博客系统」的以下技术支持。\n"))
        self.assertIn("## SUP-001：用户登录", text)
        self.assertIn("### 问题描述", text)
        self.assertIn("### 处理结果", text)
        self.assertIn("逐条对照处理结果", text)

    def test_empty_bodies_say_so(self):
        item = make_item(description="", outcome="")
        text = item_prompt(make_project(), item)
        self.assertEqual(text.count("（暂无）"), 2)


def make_case(number=1, **over):
    fields = {
        "id": f"c{number}", "project_id": "p1", "number": number, "title": "登录成功",
        "precondition": "账号已注册", "priority": "high", "status": "ready",
        "created_at": "2026-12-01 10:00:00", "updated_at": "2026-12-02 09:30:00",
        "steps": [
            TestStep(position=1, action="打开登录页", expected="看到表单"),
            TestStep(position=2, action="填对密码", expected=""),
        ],
    }
    fields.update(over)
    return TestCase(**fields)


def make_plan(**over):
    fields = {
        "id": "pl1", "project_id": "p1", "name": "第一轮",
        "description": "上线前走一遍", "status": "running",
        "start_at": "2026-12-20", "end_at": "2026-12-21",
        "created_at": "2026-12-01 10:00:00", "updated_at": "2026-12-02 09:30:00",
    }
    fields.update(over)
    return TestPlan(**fields)


def make_run(result="failed", **over):
    fields = {
        "id": "r1", "plan_id": "pl1", "case_id": "c1", "result": result,
        "note": "按钮没反应", "bug_item_id": "i9", "executed_at": "2026-12-20 10:00:00",
        "case_ref": "TC-001", "case_title": "登录成功", "bug_ref": "BUG-001",
    }
    fields.update(over)
    return TestRun(**fields)


class TestCaseDocumentTest(unittest.TestCase):
    def test_case_library_document(self):
        project = make_project()
        cases = [make_case(), make_case(number=2, title="下单", status="draft", steps=[])]
        doc = test_cases_markdown(project, cases)
        self.assertTrue(doc.startswith("# 博客系统 · 测试用例\n"))
        self.assertIn("> 用例共 2 条", doc)
        self.assertIn("> 草稿 1　|　可执行 1　|　已废弃 0", doc)
        self.assertIn("| TC-001 | 登录成功 | 高 | 可执行 | 2 |", doc)
        self.assertIn("| TC-002 | 下单 | 高 | 草稿 | 0 |", doc)
        # 每条用例在详情里重复一遍前置条件和步骤
        self.assertEqual(doc.count("### TC-001 登录成功"), 1)
        self.assertIn("**前置条件**\n\n账号已注册", doc)
        self.assertIn("| 1 | 打开登录页 | 看到表单 |", doc)
        # 没有预期的那一步留“（暂无）”，步骤为空的用例也是
        self.assertIn("（暂无）", doc)

    def test_empty_case_library(self):
        doc = test_cases_markdown(make_project(), [])
        self.assertIn("> 用例共 0 条", doc)
        self.assertNotIn("| 草稿", doc)

    def test_single_case_document(self):
        doc = test_case_markdown(make_project(), make_case())
        self.assertTrue(doc.startswith("# TC-001 登录成功\n"))
        self.assertIn("> 项目：博客系统　|　优先级：高　|　状态：可执行", doc)
        self.assertIn("## 步骤", doc)
        self.assertTrue(doc.endswith("\n"))


class TestPlanDocumentTest(unittest.TestCase):
    def test_execution_report(self):
        project = make_project()
        plan = make_plan()
        passed = make_run(result="passed", note="", bug_item_id="", bug_ref="", case_ref="TC-002")
        doc = test_plan_markdown(project, plan, [make_run(), passed])
        self.assertTrue(doc.startswith("# 博客系统 · 测试计划「第一轮」\n"))
        self.assertIn("> 状态：进行中", doc)
        self.assertIn("> 起止：2026-12-20 ~ 2026-12-21", doc)
        self.assertIn("通过 1　|　失败 1", doc)
        self.assertIn("上线前走一遍", doc)
        self.assertIn("| TC-001 | 登录成功 | 失败 | BUG-001 | 按钮没反应 |", doc)
        self.assertIn("| TC-002 | 登录成功 | 通过 | — | — |", doc)
        self.assertIn("## 失败记录", doc)
        self.assertIn("- **TC-001 登录成功**：按钮没反应（已提缺陷 BUG-001）", doc)

    def test_report_without_failures_has_no_failure_section(self):
        doc = test_plan_markdown(
            make_project(), make_plan(status="done"), [make_run(result="passed", note="", bug_ref="")]
        )
        self.assertIn("> 状态：已完成", doc)
        self.assertNotIn("## 失败记录", doc)


class HandoffTestCase(unittest.TestCase):
    """结构化交接包：工单正文 + 覆盖用例 + 关联资料 + 验收命令 + 回填清单。"""

    def setUp(self):
        self.project = make_project()
        self.item = make_item()

    def _payload(self, **overrides):
        payload = {
            "project_path": r"D:\repo\blog",
            "cases": [{
                "ref": "TC-001", "title": "邮箱登录成功", "status": "ready",
                "status_label": "可执行", "priority": "high", "priority_label": "高",
                "steps": [{"position": 1, "action": "打开登录页", "expected": "看到表单"}],
            }],
            "files": [
                {"vpath": "设计稿/a.png", "path": r"D:\docs\a.png", "missing": False},
                {"vpath": "文档/gone.md", "path": r"D:\docs\gone.md", "missing": True},
            ],
            "verification": {
                "command": "python -m pytest",
                "runner": ".venv",
                "last_result": "passed",
                "last_result_label": "通过",
                "last_run_at": "2026-12-23 09:00:00",
            },
        }
        payload.update(overrides)
        return payload

    def test_markdown_includes_every_section(self):
        doc = handoff_markdown(self.project, self.item, self._payload())
        self.assertIn("# REQ-001 用户登录", doc)
        self.assertIn("> 项目：博客系统", doc)
        self.assertIn(r"> 项目路径：D:\repo\blog", doc)
        self.assertIn("## 需求描述", doc)
        self.assertIn("## 验收标准", doc)
        self.assertIn("### TC-001 邮箱登录成功", doc)
        self.assertIn("| 1 | 打开登录页 | 看到表单 |", doc)
        self.assertIn("`设计稿/a.png`", doc)
        self.assertIn("`文档/gone.md`（文件已移动）", doc)
        self.assertIn("python -m pytest", doc)
        self.assertIn("最近结果：通过", doc)
        self.assertIn("## 回填清单", doc)
        self.assertIn("1. ", doc)

    def test_markdown_marks_missing_sections(self):
        doc = handoff_markdown(
            self.project,
            self.item,
            self._payload(cases=[], files=[], verification={"command": "", "last_result_label": "未执行"}),
        )
        self.assertIn("（暂无）", doc)
        self.assertNotIn("### TC-", doc)

    def test_json_is_machine_readable(self):
        data = handoff_json(self.project, self.item, self._payload())
        self.assertEqual(data["ref"], "REQ-001")
        self.assertEqual(data["project"]["path"], r"D:\repo\blog")
        self.assertEqual(data["cases"][0]["steps"][0]["action"], "打开登录页")
        self.assertTrue(data["files"][1]["missing"])
        self.assertEqual(data["verification"]["command"], "python -m pytest")
        self.assertEqual(len(data["checklist"]), 5)

    def test_item_prompt_stays_unchanged(self):
        prompt = item_prompt(self.project, self.item)
        self.assertIn("请为项目", prompt)
        self.assertNotIn("回填清单", prompt)
        self.assertNotIn("覆盖用例", prompt)


class RenderPromptTestCase(unittest.TestCase):
    def test_replaces_core_variables(self):
        text = render_prompt(
            "工单 {{ref}} {{title}}：{{description}} / {{outcome}} —— {{project}} {{type}}",
            make_project(), make_item(),
        )
        self.assertEqual(text, "工单 REQ-001 用户登录：邮箱和密码登录 / 能进入首页 —— 博客系统 需求")

    def test_unknown_variable_becomes_empty(self):
        self.assertEqual(render_prompt("x{{nope}}y", make_project(), make_item()), "xy")

    def test_blank_template_returns_empty(self):
        self.assertEqual(render_prompt("", make_project(), make_item()), "")

    def test_custom_type_titles_used(self):
        text = render_prompt("{{detail_title}}/{{extra_title}}", make_project(), make_item(item_type=SUPPORT))
        self.assertEqual(text, "问题描述/处理结果")

    def test_default_template_renders_without_leftover_placeholder(self):
        from project_harness.export import DEFAULT_PROMPT_TEMPLATE
        text = render_prompt(DEFAULT_PROMPT_TEMPLATE, make_project(), make_item())
        self.assertIn("REQ-001", text)
        self.assertIn("用户登录", text)
        self.assertIn("邮箱和密码登录", text)
        self.assertIn("能进入首页", text)
        self.assertNotIn("{{", text)
        self.assertIn("先阅读项目结构和相关代码", text)
        self.assertIn("只修改", text)
        self.assertIn("文件清单", text)

    def test_requirement_prompt_has_new_rules(self):
        from project_harness.export import DEFAULT_REQUIREMENT_PROMPT
        text = render_prompt(DEFAULT_REQUIREMENT_PROMPT, make_project(), make_item())
        self.assertNotIn("{{", text)
        self.assertIn("先阅读项目结构和相关代码", text)
        self.assertIn("只修改与本需求直接相关的代码", text)
        self.assertIn("文件清单", text)

    def test_bug_prompt_has_new_rules(self):
        from project_harness.export import DEFAULT_BUG_PROMPT
        text = render_prompt(DEFAULT_BUG_PROMPT, make_project(), make_item())
        self.assertNotIn("{{", text)
        self.assertIn("先阅读项目结构和相关代码", text)
        self.assertIn("定位问题根源", text)
        self.assertIn("复现步骤", text)
        self.assertIn("文件清单", text)

    def test_extra_variables_are_used(self):
        text = render_prompt("{{greeting}} {{title}}", make_project(), make_item(), {"greeting": "嗨"})
        self.assertEqual(text, "嗨 用户登录")

    def test_extra_variables_can_override_builtin(self):
        text = render_prompt("{{title}}", make_project(), make_item(), {"title": "覆盖"})
        self.assertEqual(text, "覆盖")


if __name__ == "__main__":
    unittest.main()
