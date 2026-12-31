#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实浏览器里验证「编码任务成功后自动执行」勾选框的完整链路。

窗口模式的端到端（tests/test_gui.py）依赖 pywebview + WebView2；本机 WebView2 159
环境下 pywebview 注入脚本会卡住（见 tests/test_gui.py 的说明），因此这里用项目自带的
--serve 模式 + Playwright 的 Chromium：页面、CSS、点击、轮询、Bridge /api、SQLite
和真实 PTY 编码任务都是真的，只有承载窗口换成了浏览器。

覆盖：
- 默认不勾选；点击勾选、跨过 1.5s 任务轮询不被重绘重置、保存后落库；
- 刷新页面后从数据库回显；取消勾选保存后落库与状态文案同步变化；
- 勾选时真实编码任务成功 → 自动验收命令执行，运行记录 trigger=auto；
- 取消勾选时同样成功 → 不触发自动验收。
没装 Playwright 或没有下载 Chromium 时整组跳过（不要求额外依赖）。
"""
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from wsgiref import simple_server

from project_harness.bridge import Api
from project_harness.storage import Store
from project_harness.webapp import WebApp, _QuietHandler, _ThreadingWSGIServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - 取决于测试环境
    sync_playwright = None


def _chromium_ready() -> bool:
    if sync_playwright is None:
        return False
    try:
        with sync_playwright() as p:
            return Path(p.chromium.executable_path).is_file()
    except Exception:  # noqa: BLE001 - 浏览器运行时没装好就整组跳过
        return False


CHROMIUM_READY = _chromium_ready()


def _db_auto_run(db: Path):
    conn = sqlite3.connect(db)
    try:
        return conn.execute("SELECT command, auto_run FROM item_verifications").fetchall()
    finally:
        conn.close()


@unittest.skipUnless(CHROMIUM_READY, "没装 Playwright / Chromium")
class FrontendAutoRunTestCase(unittest.TestCase):
    """一个浏览器页面 + 一个临时数据库，按界面操作逐段断言。"""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="project-harness-frontend-"))
        cls.db = cls.work / "ui.db"
        cls.workspace = cls.work / "ws"
        cls.workspace.mkdir()
        cls.store = Store(cls.db)
        cls.api = Api(cls.store, mode="browser")
        # 不修改产品代码：把工具解析换成 Python 解释器，让编码任务走真实 PTY 且立刻成功结束
        cls.api._coding._resolve = lambda key, prompt: {
            "ok": True,
            "tool": {"key": key, "name": key},
            "exe": sys.executable,
            "argv": [sys.executable, "-c", "print('coding task done')"],
        }
        app = WebApp(cls.api)
        cls.server = simple_server.make_server(
            "127.0.0.1", 0, app, server_class=_ThreadingWSGIServer,
            handler_class=_QuietHandler,
        )
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.page = cls.browser.new_page(viewport={"width": 1440, "height": 900})
        cls.page_errors = []
        cls.page.on("pageerror", lambda exc: cls.page_errors.append(str(exc)))
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/"
        try:
            cls._open_and_select_item()
        except Exception:
            cls._teardown()
            raise

    @classmethod
    def _open_and_select_item(cls):
        page = cls.page
        page.goto(cls.url)
        # CSP 是 script-src 'self'，字符串表达式会被 unsafe-eval 挡住，一律用箭头函数
        page.evaluate("() => window.harness.ready")
        page.wait_for_function("() => !window.harness.state().loading", timeout=15000)
        page.click("#new-project")
        page.wait_for_function(
            "() => window.harness.state().dialogs.includes('project-dialog')"
        )
        page.fill("#project-name", "浏览器实测项目")
        page.evaluate("() => document.getElementById('project-form').requestSubmit()")
        page.wait_for_function("() => window.harness.state().projects.length === 1")
        page.click("#new-item")
        page.wait_for_function("() => window.harness.state().dialogs.includes('item-dialog')")
        page.fill("#item-title", "验收命令勾选")
        page.evaluate("() => document.getElementById('item-form').requestSubmit()")
        page.wait_for_function("() => window.harness.state().refs.length === 1")
        cls.ref = page.evaluate("() => window.harness.state().refs[0]")
        cls._select_item()
        cls.project = cls.store.list_projects()[0]
        cls.item_id = cls.store.list_work_items(cls.project.id)[0].id
        cls.store.update_project(cls.project.id, path=str(cls.workspace))

    @classmethod
    def _select_item(cls):
        page = cls.page
        page.evaluate(
            "(ref) => { const row = [...document.querySelectorAll('#item-rows tr')]"
            ".find(r => r.querySelector('.item__ref').textContent === ref); row.click(); }",
            cls.ref,
        )
        page.wait_for_function(
            "(ref) => window.harness.state().selectedRef === ref", arg=cls.ref
        )

    @classmethod
    def _teardown(cls):
        for close in (
            lambda: cls.browser.close(),
            lambda: cls.playwright.stop(),
            lambda: cls.server.shutdown(),
            lambda: cls.api._shutdown(),
            lambda: cls.store.close(),
        ):
            try:
                close()
            except Exception:  # noqa: BLE001 - 收尾互不影响
                pass
        shutil.rmtree(cls.work, ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        cls._teardown()

    def _save(self, command: str, checked: bool) -> None:
        page = self.page
        page.fill("#verify-command", command)
        if page.is_checked("#verify-auto") != checked:
            page.click("#verify-auto")
        page.click("#save-verify")
        page.wait_for_function(
            "(cmd) => window.harness.state().verification && "
            "window.harness.state().verification.command === cmd",
            arg=command, timeout=10000,
        )
        # 保存后的文案由 renderClosure() 重绘，等一小拍再断言
        time.sleep(0.25)

    def test_checkbox_round_trip_and_persistence(self):
        """勾选 → 落库 → 刷新回显 → 取消 → 落库，全程走真实界面。"""
        page = self.page
        self.assertTrue(page.is_visible("#verify-command"), "验收区块应可见")
        self.assertFalse(page.is_checked("#verify-auto"), "默认必须是关闭的")

        # 勾上之后先跨过 1.5s 的编码任务轮询，确认未保存的勾选不会被重绘冲掉
        page.click("#verify-auto")
        time.sleep(2.0)
        self.assertTrue(page.is_checked("#verify-auto"), "轮询不应重置未保存的勾选")
        page.fill("#verify-command", "python -m pytest -q")
        page.click("#save-verify")
        page.wait_for_function(
            "() => window.harness.state().verification && "
            "window.harness.state().verification.command.includes('pytest')", timeout=10000,
        )
        self.assertEqual(_db_auto_run(self.db), [("python -m pytest -q", 1)])
        self.assertIn("编码任务成功后自动执行", page.inner_text("#verify-status"))

        # 刷新：不依赖浏览器存储，勾选从数据库回显
        page.reload()
        page.evaluate("() => window.harness.ready")
        page.wait_for_function("() => !window.harness.state().loading", timeout=15000)
        page.wait_for_function("() => window.harness.state().refs.length === 1")
        self._select_item()
        self.assertTrue(page.is_checked("#verify-auto"), "刷新后应回显勾选")
        self.assertEqual(page.input_value("#verify-command"), "python -m pytest -q")
        self.assertIn("编码任务成功后自动执行", page.inner_text("#verify-status"))

        page.click("#verify-auto")
        self.assertFalse(page.is_checked("#verify-auto"))
        page.click("#save-verify")
        time.sleep(0.4)
        self.assertEqual(_db_auto_run(self.db), [("python -m pytest -q", 0)])
        self.assertNotIn("编码任务成功后自动执行", page.inner_text("#verify-status"))
        self.assertEqual(self.page_errors, [], "界面不应有 JS 异常")

    def test_auto_verify_only_when_checked(self):
        """勾选时真实 PTY 任务成功触发自动验收；取消后同样成功则不触发。"""
        cmd = (
            f'"{sys.executable}" -c '
            '"import pathlib; pathlib.Path(\'verified.txt\').write_text(\'ok\')"'
        )
        self._save(cmd, checked=True)
        self.assertEqual(_db_auto_run(self.db)[0][1], 1)

        def start_task():
            result = self.api.start_coding_task(
                self.item_id, "opencode", "写点东西", str(self.workspace)
            )
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["task"]["status"], "running")

        def wait_auto_runs(expected: int):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                runs = [
                    run for run in self.api.list_item_runs(self.item_id)["runs"]
                    if run["trigger"] == "auto"
                ]
                if len(runs) >= expected:
                    return runs
                time.sleep(0.2)
            self.fail(f"没有等到 {expected} 条自动验收运行记录")

        start_task()
        runs = wait_auto_runs(1)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(runs[0]["result"], "passed")
        self.assertTrue((self.workspace / "verified.txt").is_file(), "验收命令应在任务目录里执行")
        self.assertEqual(
            self.api.get_item_verification(self.item_id)["verification"]["last_result"],
            "passed",
        )

        # 关掉勾选：同样的成功任务不应该再触发一条 auto
        self._save(cmd, checked=False)
        self.assertEqual(_db_auto_run(self.db)[0][1], 0)
        (self.workspace / "verified.txt").unlink()
        start_task()
        time.sleep(1.0)
        runs = [
            run for run in self.api.list_item_runs(self.item_id)["runs"]
            if run["trigger"] == "auto"
        ]
        self.assertEqual(len(runs), 1, runs)
        self.assertFalse((self.workspace / "verified.txt").exists())
        self.assertEqual(self.page_errors, [], "界面不应有 JS 异常")

    def test_concurrency_limit_editable_in_settings_page(self):
        """设置页里改并发上限：存进库，并且后端的任务管理器立刻用上这个值。"""
        page = self.page
        page.click("#open-settings")
        page.wait_for_function("() => window.harness.state().page === 'settings'")
        field = page.locator("#settings-coding-max-running")
        self.assertTrue(field.is_visible(), "设置页应能看到并发上限输入框")
        self.assertEqual(field.input_value(), "2", "默认应是 2")

        field.fill("1")
        page.press("#settings-coding-max-running", "Tab")
        page.wait_for_function(
            "() => window.harness.state().settings.coding_max_running === '1'",
            timeout=10000,
        )
        self.assertEqual(self.api._coding.max_running, 1, "后端应立刻用上新的上限")

        # 填回默认：前端存空串（等于恢复默认），库里不再有这一项，后端回到 2
        field.fill("2")
        page.press("#settings-coding-max-running", "Tab")
        page.wait_for_function(
            "() => !window.harness.state().settings.coding_max_running", timeout=10000,
        )
        page.wait_for_function(
            "() => document.getElementById('settings-coding-max-running').value === '2'",
            timeout=10000,
        )
        self.assertEqual(self.api._coding.max_running, 2)

        # 越界值：前端直接退回库里原来的值，并提示
        field.fill("9")
        page.press("#settings-coding-max-running", "Tab")
        page.wait_for_function(
            "() => document.getElementById('settings-coding-max-running').value === '2'",
            timeout=10000,
        )
        self.assertEqual(self.api._coding.max_running, 2)
        self.assertEqual(self.page_errors, [], "界面不应有 JS 异常")


if __name__ == "__main__":
    unittest.main()
