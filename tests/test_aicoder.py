#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动 vibe coding 的纯逻辑单测：提示词拼装、工具探测、启动参数。"""
import tempfile
import unittest
from pathlib import Path

from project_harness import aicoder
from project_harness.models import ItemType, WorkItem


class _Item:
    """给 build_prompt 用的轻量工单替身（只需要几个属性）。"""

    def __init__(self, ref, title, description, outcome, detail_titles):
        self.ref = ref
        self.title = title
        self.description = description
        self.outcome = outcome
        self.detail_titles = detail_titles


class BuildPromptTestCase(unittest.TestCase):
    def test_combines_ref_title_description_and_outcome(self):
        item = _Item("REQ-001", "登录功能", "支持邮箱登录", "邮箱密码正确时能进入首页", ("需求描述", "验收标准"))
        prompt = aicoder.build_prompt(item)
        self.assertIn("REQ-001", prompt)
        self.assertIn("登录功能", prompt)
        self.assertIn("需求描述：", prompt)
        self.assertIn("支持邮箱登录", prompt)
        self.assertIn("验收标准：", prompt)
        self.assertIn("邮箱密码正确时能进入首页", prompt)

    def test_bug_wording_comes_from_the_type(self):
        item = _Item("BUG-003", "白屏", "打开登录页白屏", "正常显示登录表单", ("缺陷描述", "期望结果"))
        prompt = aicoder.build_prompt(item)
        self.assertIn("缺陷描述：", prompt)
        self.assertIn("期望结果：", prompt)

    def test_blank_sections_are_skipped(self):
        item = _Item("REQ-002", "只填标题", "", "", ("需求描述", "验收标准"))
        prompt = aicoder.build_prompt(item)
        self.assertIn("只填标题", prompt)
        self.assertNotIn("需求描述：", prompt)
        self.assertNotIn("验收标准：", prompt)

    def test_real_work_item_uses_its_type_titles(self):
        bug_type = ItemType(key="bug", name="缺陷", prefix="BUG", detail_title="缺陷描述", extra_title="期望结果")
        item = WorkItem(
            id="x", project_id="p", number=7, title="导出", type="bug",
            description="点了没反应", outcome="应导出文件", item_type=bug_type,
        )
        prompt = aicoder.build_prompt(item)
        self.assertIn("BUG-007", prompt)
        self.assertIn("缺陷描述：", prompt)
        self.assertIn("期望结果：", prompt)


class ProbeToolsTestCase(unittest.TestCase):
    def test_reports_installed_and_missing(self):
        installed = {"opencode": r"C:\bin\opencode.exe"}

        def which(name):
            return installed.get(name)

        def run(_cmd):
            return "1.2.3"

        results = aicoder.probe_tools(which=which, run=run)
        by_key = {row["key"]: row for row in results}
        self.assertTrue(by_key["opencode"]["installed"])
        self.assertEqual(by_key["opencode"]["version"], "1.2.3")
        self.assertFalse(by_key["claude"]["installed"])
        self.assertEqual(by_key["claude"]["version"], "")

    def test_opencode_is_the_first_tool(self):
        self.assertEqual(aicoder.CODING_TOOLS[0]["key"], "opencode")

    def test_antigravity_is_detected_when_agy_is_on_path(self):
        results = aicoder.probe_tools(which=lambda n: r"C:\agy\agy.exe" if n == "agy" else None, run=lambda _cmd: "1.0.10")
        row = next(r for r in results if r["key"] == "antigravity")
        self.assertEqual(row["name"], "Antigravity")
        self.assertTrue(row["installed"])
        self.assertEqual(row["version"], "1.0.10")
        self.assertEqual(row["path"], r"C:\agy\agy.exe")


class LaunchTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_builds_prompt_arguments_and_runs_in_project_dir(self):
        captured = {}

        def popen(exe, args, cwd):
            captured["exe"] = exe
            captured["args"] = list(args)
            captured["cwd"] = cwd

        result = aicoder.launch(
            "opencode", str(self.root), "做个登录页",
            which=lambda name: r"C:\bin\opencode.exe", popen=popen,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(captured["cwd"], self.root)
        # opencode 用 --prompt 进入交互式 TUI（不再用一次性的 run 子命令）
        self.assertEqual(captured["args"], ["--prompt", "做个登录页"])

    def test_cursor_uses_cursor_agent_with_positional_prompt(self):
        captured = {}

        def popen(exe, args, cwd):
            captured["exe"] = exe
            captured["args"] = list(args)

        aicoder.launch("cursor", str(self.root), "做个登录页", which=lambda n: "cursor-agent", popen=popen)
        self.assertEqual(captured["exe"], "cursor-agent")
        self.assertEqual(captured["args"], ["做个登录页"])

    def test_aider_uses_message_flag(self):
        captured = {}

        def popen(exe, args, cwd):
            captured["args"] = list(args)

        aicoder.launch("aider", str(self.root), "修复分页", which=lambda n: "aider", popen=popen)
        self.assertEqual(captured["args"], ["--message", "修复分页"])

    def test_opencode_multiline_prompt_is_collapsed_to_one_line(self):
        # opencode 的 TUI 把换行当回车、只发第一行，所以多行提示词必须先压成一行
        captured = {}

        def popen(exe, args, cwd):
            captured["args"] = list(args)

        prompt = "请按下面完成开发：\n工单：REQ-001 登录\n\n验收标准：\n能进入首页"
        aicoder.launch("opencode", str(self.root), prompt, which=lambda n: "opencode", popen=popen)
        expected = "请按下面完成开发： 工单：REQ-001 登录 验收标准： 能进入首页"
        self.assertEqual(captured["args"], ["--prompt", expected])
        self.assertNotIn("\n", captured["args"][1])

    def test_atomcode_uses_prompt_flag(self):
        captured = {}

        def popen(exe, args, cwd):
            captured["exe"] = exe
            captured["args"] = list(args)

        aicoder.launch("atomcode", str(self.root), "修复分页", which=lambda n: "atomcode", popen=popen)
        self.assertEqual(captured["exe"], "atomcode")
        self.assertEqual(captured["args"], ["--prompt", "修复分页"])

    def test_aider_keeps_multiline_prompt(self):
        # 没标 join_prompt_lines 的工具（aider 的 --message 一次性执行）保留原始换行
        captured = {}

        def popen(exe, args, cwd):
            captured["args"] = list(args)

        prompt = "第一行\n第二行"
        aicoder.launch("aider", str(self.root), prompt, which=lambda n: "aider", popen=popen)
        self.assertEqual(captured["args"], ["--message", "第一行\n第二行"])

    def test_antigravity_uses_prompt_interactive_flag(self):
        # agy 的 --prompt 是 --print 的别名（非交互），带首条提示词进入交互会话必须用 --prompt-interactive
        captured = {}

        def popen(exe, args, cwd):
            captured["exe"] = exe
            captured["args"] = list(args)
            captured["cwd"] = cwd

        prompt = "请按下面完成开发：\n工单：REQ-001 登录"
        result = aicoder.launch("antigravity", str(self.root), prompt, which=lambda n: r"C:\agy\agy.exe" if n == "agy" else None, popen=popen)
        self.assertTrue(result["ok"])
        self.assertEqual(captured["exe"], r"C:\agy\agy.exe")
        self.assertEqual(captured["cwd"], self.root)
        self.assertEqual(captured["args"], ["--prompt-interactive", prompt])
        self.assertNotIn("--prompt", captured["args"])
        self.assertNotIn("--print", captured["args"])

    def test_antigravity_is_resolved_for_embedded_terminal(self):
        # 前端 vibe 对话框走内嵌终端，启动参数同样来自 resolve
        resolved = aicoder.resolve("antigravity", "修复分页", which=lambda n: "agy.exe" if n == "agy" else None)
        self.assertTrue(resolved["ok"])
        self.assertEqual(resolved["argv"], ["agy.exe", "--prompt-interactive", "修复分页"])
        self.assertTrue(resolved["tool"]["interactive"])

    def test_unknown_tool_is_rejected(self):
        result = aicoder.launch("nope", str(self.root), "x", which=lambda n: "nope", popen=lambda *a: None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "validation")

    def test_missing_executable_is_reported(self):
        result = aicoder.launch("opencode", str(self.root), "x", which=lambda n: None, popen=lambda *a: None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "not_found")

    def test_missing_project_dir_is_reported(self):
        result = aicoder.launch(
            "opencode", str(self.root / "nope"), "x",
            which=lambda n: "opencode", popen=lambda *a: None,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "info")

    def test_blank_prompt_is_rejected(self):
        result = aicoder.launch("opencode", str(self.root), "   ", which=lambda n: "opencode", popen=lambda *a: None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "validation")

    def test_oserror_from_popen_is_wrapped(self):
        def popen(*_a):
            raise OSError("boom")

        result = aicoder.launch("opencode", str(self.root), "x", which=lambda n: "opencode", popen=popen)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "io")


if __name__ == "__main__":
    unittest.main()