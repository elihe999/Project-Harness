# -*- coding: utf-8 -*-
"""静态契约与纯函数测试：编码任务分区标签页（不依赖 pywebview / Playwright）。

运行：python -m unittest tests.test_frontend_coding_section -v
"""
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "project_harness" / "web"


class _DomInspector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = {}
        self.coding_section_attrs = None
        self.coding_section_tags = []
        self._in_coding = False
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        el_id = attr_dict.get("id")
        if el_id:
            self.ids[el_id] = self.ids.get(el_id, 0) + 1
        if el_id == "coding-page":
            self.coding_section_attrs = attr_dict
            self._in_coding = True
            self._depth = 1
        elif self._in_coding:
            self._depth += 1
        if self._in_coding:
            self.coding_section_tags.append((tag, attr_dict))

    def handle_endtag(self, tag):
        if self._in_coding:
            self._depth -= 1
            if self._depth == 0:
                self._in_coding = False


class CodingSectionMarkupTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.js = (WEB / "app.js").read_text(encoding="utf-8")
        cls.css = (WEB / "app.css").read_text(encoding="utf-8")
        cls.parser = _DomInspector()
        cls.parser.feed(cls.html)

    def test_tab_order_and_attributes(self):
        ids = list(dict.fromkeys(re.findall(r'id="(section-tab-[^"]+)"', self.html)))
        self.assertIn("section-tab-coding", ids)
        self.assertLess(ids.index("section-tab-canvas"), ids.index("section-tab-coding"))
        self.assertLess(ids.index("section-tab-coding"), ids.index("section-tab-automation"))
        self.assertIn('data-section="coding" aria-controls="coding-page"', self.html)
        attrs = self.parser.coding_section_attrs
        self.assertIsNotNone(attrs)
        self.assertIn("hidden", attrs)
        self.assertEqual(attrs.get("aria-label"), "编码任务")

    def test_unique_ids_and_el_mapping(self):
        for key, count in self.parser.ids.items():
            self.assertEqual(count, 1, f"duplicate DOM id: {key}")
        static_only = {'coding-toolbar', 'coding-content', 'coding-list-pane', 'coding-detail'}
        coding_ids = [
            key for key in self.parser.ids
            if key.startswith('coding') and key not in static_only
        ]
        referenced = set(re.findall(r"\$\('([^']+)'\)", self.js))
        for el_id in coding_ids:
            self.assertIn(el_id, referenced, f"{el_id} not referenced via $() in app.js")
        for match in re.finditer(r"\n  (coding\w+): \$\('([^']+)'\),", self.js):
            self.assertIn(match.group(2), self.parser.ids)
        self.assertTrue(
            {"coding-toolbar", "coding-content", "coding-list-pane", "coding-detail"}.issubset(
                set(self.parser.ids)
            )
        )

    def test_csp_compliance_in_coding_markup_and_js(self):
        self.assertIsNotNone(self.parser.coding_section_attrs)
        for tag, attrs in self.parser.coding_section_tags:
            for name in attrs:
                self.assertFalse(name.lower().startswith("on"), f"inline event {name} on <{tag}>")
            self.assertNotIn("style", attrs, f"inline style attribute on <{tag}>")
        start = self.js.index("// ── 编码任务分区：纯函数开始")
        end = self.js.index("// ── 渲染：测试")
        block = self.js[start:end]
        self.assertNotIn(".innerHTML", block)
        self.assertNotIn("localStorage", block)
        self.assertNotIn("sessionStorage", block)
        self.assertNotIn("eval(", block)

    def test_section_wiring_and_api_argument_order(self):
        self.assertIn("['tests', 'files', 'canvas', 'coding', 'automation', 'config']", self.js)
        self.assertIn("el.codingPage.hidden = section !== 'coding';", self.js)
        # bridge 签名是 (item_id, project_id, active_only, limit)：第一个参数必须是 item_id 空串
        self.assertIn("call('list_coding_tasks', '', projectId, false, state.coding.limit)", self.js)
        self.assertIn("resetCodingSectionState();", self.js)
        self.assertIn("scheduleCodingSectionPoll();", self.js)

    def test_css_workspace_grid_and_tokens_exist(self):
        self.assertIn(
            '.workspace[data-section="tests"],\n.workspace[data-section="files"],\n'
            '.workspace[data-section="canvas"],\n.workspace[data-section="coding"] {',
            self.css,
        )
        root_block = self.css[self.css.index(":root {"):self.css.index(":root[data-theme")]
        defined = set(re.findall(r"(--[\w-]+)\s*:", root_block))
        coding_start = self.css.index("/* ── 编码任务：左侧执行记录")
        coding_end = self.css.index("/* ── 自动化：任务列表与执行历史")
        block = self.css[coding_start:coding_end]
        for token in re.findall(r"var\((--[\w-]+)", block):
            self.assertIn(token, defined, f"undefined design token var({token})")


class CodingLimitSettingMarkupTestCase(unittest.TestCase):
    """并发上限的接线：设置页有输入框，前端存的是 coding_max_running 这项设置。"""

    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.js = (WEB / "app.js").read_text(encoding="utf-8")

    def test_settings_panel_has_the_number_input(self):
        self.assertIn('id="settings-coding-max-running"', self.html)
        position = self.html.index('id="settings-coding-max-running"')
        start = self.html.rindex("<input", 0, position)
        block = self.html[start:position + 200]
        self.assertIn('type="number"', block)
        self.assertIn('min="1"', block)
        self.assertIn('max="8"', block)
        # 必须在「常规」设置面板里
        panel_start = self.html.index('id="settings-panel-general"')
        panel_end = self.html.index('id="settings-panel-terminal"')
        self.assertLess(panel_start, self.html.index('id="settings-coding-max-running"'))
        self.assertLess(self.html.index('id="settings-coding-max-running"'), panel_end)

    def test_frontend_saves_the_setting_key(self):
        self.assertIn("settingsCodingMaxRunning: $('settings-coding-max-running')", self.js)
        self.assertIn("call('save_setting', 'coding_max_running', value)", self.js)
        self.assertIn("function codingMaxRunning()", self.js)
        self.assertIn("el.settingsCodingMaxRunning.value = codingMaxRunning();", self.js)
        # vibe 弹窗里要能看到当前上限
        self.assertIn('id="vibe-hint"', self.html)
        self.assertIn("codingMaxRunning()", self.js)

    def test_backend_accepts_the_setting_key(self):
        from project_harness.storage import SETTINGS, ValidationError, _validate_setting
        self.assertIn("coding_max_running", SETTINGS)
        self.assertEqual(_validate_setting("coding_max_running", "4"), "4")
        self.assertEqual(_validate_setting("coding_max_running", ""), "")
        for bad in ("9", "0", "abc"):
            with self.assertRaises(ValidationError):
                _validate_setting("coding_max_running", bad)


class CodingSectionNodeTestCase(unittest.TestCase):
    def test_node_syntax_and_pure_helpers(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        check = subprocess.run(
            [node, "--check", str(WEB / "app.js")],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(check.returncode, 0, check.stderr)
        pure = subprocess.run(
            [node, "--test", str(ROOT / "tests" / "test_coding_section.mjs")],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(pure.returncode, 0, pure.stdout + "\n" + pure.stderr)


if __name__ == "__main__":
    unittest.main()
