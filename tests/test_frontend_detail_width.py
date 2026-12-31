#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实浏览器里验证工单详情宽度：默认 480px、拖拽限宽 360–720px、落库回显与窄窗口隐藏手柄。

与 test_frontend_auto_run.py 一样走 --serve + Playwright Chromium（没装时整组跳过）：
页面、CSS 容器查询、PointerEvent 拖拽、Bridge /api 和 SQLite 都是真的。
"""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from wsgiref import simple_server

from project_harness.bridge import Api
from project_harness.storage import Store
from project_harness.webapp import WebApp, _QuietHandler, _ThreadingWSGIServer

ROOT = Path(__file__).resolve().parents[1]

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


@unittest.skipUnless(CHROMIUM_READY, "没装 Playwright / Chromium")
class FrontendDetailWidthTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="project-harness-detail-width-"))
        cls.db = cls.work / "ui.db"
        cls.store = Store(cls.db)
        cls.api = Api(cls.store, mode="browser")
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
            cls.page.goto(cls.url)
            cls.page.evaluate("() => window.harness.ready")
            cls.page.wait_for_function("() => !window.harness.state().loading", timeout=15000)
            cls.page.click("#new-project")
            cls.page.wait_for_function("() => window.harness.state().dialogs.includes('project-dialog')")
            cls.page.fill("#project-name", "详情宽度项目")
            cls.page.evaluate("() => document.getElementById('project-form').requestSubmit()")
            cls.page.wait_for_function("() => window.harness.state().projects.length === 1")
            cls.page.click("#new-item")
            cls.page.wait_for_function("() => window.harness.state().dialogs.includes('item-dialog')")
            cls.page.fill("#item-title", "详情宽度条目")
            cls.page.evaluate("() => document.getElementById('item-form').requestSubmit()")
            cls.page.wait_for_function("() => window.harness.state().refs.length === 1")
            cls.page.evaluate("() => document.querySelector('#item-rows tr').click()")
            cls.page.wait_for_function("() => !document.getElementById('detail-body').hidden")
        except Exception:
            cls._teardown()
            raise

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

    def _panel_width(self) -> float:
        return self.page.locator("#detail-pane").bounding_box()["width"]

    def _drag_by(self, dx: float) -> None:
        box = self.page.locator("#detail-resizer").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + 200
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(x + dx, y, steps=12)
        self.page.mouse.up()

    def test_default_width_is_480(self):
        # 双击复位用 Playwright 的双击（DOM 元素上没有 dblclick() 方法）
        self.page.dblclick("#detail-resizer")
        self.page.wait_for_function("() => window.harness.state().detailWidth === 480")
        self.assertAlmostEqual(self._panel_width(), 480, delta=1)

    def test_drag_clamps_persists_and_resets(self):
        # 往左大幅拖：不能超过固定上限 720（容器也允许 720 时取 720）
        self._drag_by(-600)
        self.page.wait_for_function("() => !document.getElementById('detail-resizer').classList.contains('is-dragging')")
        width = self.page.evaluate("() => window.harness.state().detailWidth")
        self.assertLessEqual(width, 720)
        self.assertAlmostEqual(self._panel_width(), width, delta=1)
        self.page.wait_for_function("(w) => window.harness.state().settings.detail_width === String(w)", arg=width)
        self.assertEqual(self.store.get_settings()["detail_width"], str(int(round(width))))
        self.assertGreaterEqual(self.page.locator("#item-pane").bounding_box()["width"], 399)

        # 往右大幅拖：不能小于 360
        self._drag_by(900)
        self.page.wait_for_function("(w) => window.harness.state().settings.detail_width === String(w)", arg=360)
        self.assertAlmostEqual(self._panel_width(), 360, delta=1)

        # 刷新后从数据库恢复
        self.page.reload()
        self.page.evaluate("() => window.harness.ready")
        self.page.wait_for_function("() => !window.harness.state().loading", timeout=15000)
        self.assertAlmostEqual(self._panel_width(), 360, delta=1)

        # 双击恢复默认 480，并清掉设置项
        self.page.dblclick("#detail-resizer")
        self.page.wait_for_function("() => window.harness.state().detailWidth === 480")
        self.page.wait_for_function("() => window.harness.state().settings.detail_width === undefined")
        self.assertNotIn("detail_width", self.store.get_settings())

    def test_keyboard_bounds_and_narrow_layout_hides_handle(self):
        self.page.focus("#detail-resizer")
        self.page.keyboard.press("Home")
        self.page.wait_for_function("() => window.harness.state().detailWidth === 360")
        self.page.keyboard.press("End")
        self.page.wait_for_function(
            "() => window.harness.state().detailWidth <= 720"
            " && document.getElementById('detail-resizer').getAttribute('aria-valuenow')"
            " === String(window.harness.state().detailWidth)"
        )
        end_width = self.page.evaluate("() => window.harness.state().detailWidth")
        self.assertGreater(end_width, 480)
        self.page.dblclick("#detail-resizer")
        self.page.wait_for_function("() => window.harness.state().detailWidth === 480")

        # 窄窗口（主容器 < 860px）详情移到下方，拖拽手柄隐藏
        self.page.set_viewport_size({"width": 800, "height": 900})
        self.page.wait_for_function(
            "() => getComputedStyle(document.getElementById('detail-resizer')).display === 'none'"
        )
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.page.wait_for_function(
            "() => getComputedStyle(document.getElementById('detail-resizer')).display !== 'none'"
        )
        self.assertEqual(self.page_errors, [])
