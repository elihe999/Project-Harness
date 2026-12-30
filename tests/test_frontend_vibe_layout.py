# -*- coding: utf-8 -*-
"""「自动 vibe coding」三栏对话框静态契约 + Node 假 DOM 交互测试（不依赖 pywebview/Playwright）。"""
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "project_harness" / "web"


class _VibeDialogInspector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._in_dialog = False
        self._depth = 0
        self.tags = []
        self.ids = {}
        self.template_tag = None
        self.layout_children_classes = []
        self._in_layout = False
        self._layout_depth = 0

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        el_id = d.get("id")
        if el_id:
            self.ids[el_id] = self.ids.get(el_id, 0) + 1
        if el_id == "vibe-dialog":
            self._in_dialog = True
            self._depth = 1
            return
        if self._in_dialog:
            self._depth += 1
            self.tags.append((tag, d))
            if el_id == "vibe-template":
                self.template_tag = (tag, d)
            if self._in_layout:
                self._layout_depth += 1
            if d.get("class") == "vibe-layout" or (d.get("class", "").startswith("vibe-layout ")):
                self._in_layout = True
                self._layout_depth = 1

    def handle_endtag(self, tag):
        if self._in_dialog:
            self._depth -= 1
            if self._in_layout:
                self._layout_depth -= 1
                if self._layout_depth == 0:
                    self._in_layout = False
            if self._depth == 0:
                self._in_dialog = False


class VibeDialogLayoutTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.js = (WEB / "app.js").read_text(encoding="utf-8")
        cls.css = (WEB / "app.css").read_text(encoding="utf-8")
        cls.parser = _VibeDialogInspector()
        cls.parser.feed(cls.html)
        s = cls.parser.tags
        ids_in_order = [d.get("id") for _, d in s if d.get("id")]
        cls.ids_in_dialog_order = ids_in_order

    def test_three_column_order_and_prompt_area(self):
        # 三栏顶层子节点顺序：.vibe-side → .vibe-center → #vibe-terms
        snippet = self.html[self.html.index('<div class="vibe-layout">'):self.html.index('id="vibe-terms"')]
        self.assertIn('class="vibe-side"', snippet)
        self.assertIn('class="vibe-center"', snippet)
        self.assertLess(snippet.index('class="vibe-side"'), snippet.index('class="vibe-center"'))

        # 模板区域是 radiogroup 卡片容器，不再是下拉 select
        self.assertIsNotNone(self.parser.template_tag)
        tag, attrs = self.parser.template_tag
        self.assertEqual(tag, "div")
        self.assertEqual(attrs.get("role"), "radiogroup")

        # 工具展开/收小箭头按钮位于工具列表 #vibe-tools 之后
        ids = self.ids_in_dialog_order
        self.assertLess(ids.index("vibe-tools"), ids.index("vibe-tools-toggle"))
        self.assertLess(ids.index("vibe-tools-toggle"), ids.index("vibe-template"))
        self.assertIn('id="vibe-prompt"', self.html)
        self.assertIn('vibe-prompt-area', self.html)
        self.assertIn('.vibe-tools li.vibe-tool-item.is-hidden {\n  display: none;', self.css)

        # 无内联事件 / 内联样式
        for tag, attrs in self.parser.tags:
            self.assertNotIn("style", attrs)
            for k in attrs:
                self.assertFalse(k.lower().startswith("on"))

    def test_el_mapping_and_css_tokens_exist(self):
        referenced = set(re.findall(r"\$\('([^']+)'\)", self.js))
        for el_id in ("vibe-tools", "vibe-tools-toggle", "vibe-template", "vibe-prompt"):
            self.assertIn(el_id, referenced)
        # 模板卡片函数段里不再使用 Option
        s = self.js.index("/** vibe 对话框的模板卡片列表")
        e = self.js.index("// ── vibe 对话框右侧", s)
        self.assertNotIn("new Option", self.js[s:e])

        root_block = self.css[self.css.index(":root {"):self.css.index(":root[data-theme")]
        defined = set(re.findall(r"(--[\w-]+)\s*:", root_block))
        c_start = self.css.index("/* 「自动 vibe coding」")
        c_end = self.css.index("/* ── P1：迭代筛选")
        for token in re.findall(r"var\((--[\w-]+)", self.css[c_start:c_end]):
            self.assertIn(token, defined, f"undefined design token var({token})")

    def test_gui_scenarios_use_cards_not_select_options(self):
        gs = (ROOT / "tests" / "gui_scenarios.js").read_text(encoding="utf-8")
        self.assertNotIn("$('#vibe-template').options", gs)
        self.assertIn('input[name="vibe-template"]', gs)


class VibeDialogNodeTestCase(unittest.TestCase):
    def test_node_syntax_and_dom_sandbox_logic(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for target in (WEB / "app.js", ROOT / "tests" / "gui_scenarios.js"):
            check = subprocess.run([node, "--check", str(target)], capture_output=True, text=True, timeout=60)
            self.assertEqual(check.returncode, 0, check.stderr)
        run = subprocess.run(
            [node, "--test", str(ROOT / "tests" / "test_vibe_layout.mjs")],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(run.returncode, 0, run.stdout + "\n" + run.stderr)


if __name__ == "__main__":
    unittest.main()
