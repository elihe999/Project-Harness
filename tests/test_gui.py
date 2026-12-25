#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端测试：在真实的 pywebview 窗口里把完整流程走一遍。

- WindowEndToEndTestCase：子进程运行 tests/gui_runner.py，在窗口里执行 tests/gui_scenarios.js
  （点击、输入、提交、按键都走真实界面），再按场景逐个断言；
- PersistenceTestCase：用界面建数据、改界面偏好，关掉窗口后用同一个数据库再开一个窗口，
  确认它们都还在，而且全都存在同一个 SQLite 文件里；
- LaunchTestCase：用 python main.py --db <临时库> 真正启动一次，确认窗口出现、按系统缩放比例渲染、
  能正常退出（仅 Windows）。

运行时窗口会出现十几秒然后自行关闭。pywebview 要求在主线程里启动事件循环，所以都放在子进程里跑；
没装 pywebview，或设置了环境变量 PROJECT_HARNESS_SKIP_GUI 时跳过。
"""
import ctypes
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tests" / "gui_runner.py"
WINDOW_TITLE = "project-harness"
WM_CLOSE = 0x0010
LOGPIXELSX = 88


def _skip_reason():
    if os.environ.get("PROJECT_HARNESS_SKIP_GUI"):
        return "设置了 PROJECT_HARNESS_SKIP_GUI"
    try:
        import webview  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺依赖时 pywebview 可能抛出各种导入错误
        return "没有安装 pywebview：pip install -r requirements.txt"
    return None


GUI_SKIP = _skip_reason()


def _run(command, timeout):
    return subprocess.run(
        command, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, env={**os.environ, "PYTHONUTF8": "1"},
    )


def _tail(text, size=2000):
    return text[-size:] if text else "(没有输出)"


def _remove_tree(folder: Path, attempts: int = 40) -> None:
    """删掉运行时目录。WebView2 的进程要在窗口关闭后一会儿才放开用户数据文件，所以重试几次。"""
    for _ in range(attempts):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.25)


@unittest.skipUnless(GUI_SKIP is None, GUI_SKIP or "")
class WindowEndToEndTestCase(unittest.TestCase):
    """一个窗口里顺序跑完所有场景，再按场景逐个断言。"""

    @classmethod
    def setUpClass(cls):
        completed = _run([sys.executable, str(RUNNER)], timeout=360)
        cls.stderr = completed.stderr
        line = next((entry for entry in reversed(completed.stdout.splitlines()) if entry.startswith("{")), "")
        cls.returncode = completed.returncode
        cls.report = json.loads(line) if line else {}

    def test_runner_finished_without_errors(self):
        self.assertEqual(self.returncode, 0, f"运行器退出码 {self.returncode}\n{_tail(self.stderr)}")
        self.assertNotIn("error", self.report, f"场景脚本出错：{self.report.get('error')}")

    def test_every_scenario_passed(self):
        scenarios = self.report.get("scenarios")
        self.assertIsInstance(scenarios, list, f"没有拿到场景结果\n{_tail(self.stderr)}")
        failed = {item["name"]: item["details"] for item in scenarios if not item["ok"]}
        self.assertEqual(failed, {}, "未通过的端到端场景")
        self.assertGreaterEqual(len(scenarios), 20, "场景数量比预期少")

    def test_exported_markdown_contains_the_work_items(self):
        saved = self.report.get("saved", {})
        self.assertIn("博客系统-工单文档.md", saved)
        self.assertIn("REQ-001-用户登录.md", saved)
        for expected in ("# 博客系统 · 工单文档", "REQ-001", "用户登录", "输入正确的邮箱和密码能进入首页"):
            self.assertIn(expected, saved["博客系统-工单文档.md"])
        prompt = saved["REQ-001-用户登录.md"]
        for expected in ("博客系统", "REQ-001", "用户登录", "验收标准"):
            self.assertIn(expected, prompt)

    def test_exported_project_document_includes_bugs(self):
        # 缺陷场景的文档：缺陷有自己的清单、详情和两段标题，没有工单的类型不占版面
        document = self.report.get("saved", {}).get("缺陷演示二-工单文档.md", "")
        for expected in ("## 缺陷清单", "| BUG-001 | 头像上传失败 |", "**缺陷描述**", "**期望结果**"):
            self.assertIn(expected, document)
        self.assertNotIn("## 需求清单", document, "没有需求的类型不该出现在文档里")

    def test_exported_project_document_includes_custom_types(self):
        # 自定义的“技术支持”类型也进同一份文档，清单和详情都用自己的名字和文案
        document = self.report.get("saved", {}).get("支持中心-工单文档.md", "")
        for expected in ("## 技术支持清单", "| SUP-001 | 导出失败 |", "## 技术支持详情", "**问题描述**", "**处理结果**"):
            self.assertIn(expected, document)

    def test_browse_button_went_through_the_native_folder_picker(self):
        self.assertIn("picked_with", self.report, "“浏览…”按钮没有调用选择目录对话框")


@unittest.skipUnless(GUI_SKIP is None, GUI_SKIP or "")
@unittest.skipUnless(sys.platform == "win32", "原生对话框只在 Windows 上验证")
class NativeDialogTestCase(unittest.TestCase):
    """真实的系统对话框：选目录、多选文件、添加资料文件夹、重新定位、取消、另存为。
    tests/dialog_driver.py 用系统消息驱动弹出的对话框。
    """

    @classmethod
    def setUpClass(cls):
        completed = _run([sys.executable, str(RUNNER), "native"], timeout=180)
        cls.stderr = completed.stderr
        line = next((entry for entry in reversed(completed.stdout.splitlines()) if entry.startswith("{")), "")
        cls.returncode = completed.returncode
        cls.report = json.loads(line) if line else {}

    def test_runner_finished_without_errors_or_dialog_tracebacks(self):
        self.assertEqual(self.returncode, 0, f"运行器退出码 {self.returncode}\n{_tail(self.stderr)}")
        self.assertNotIn("error", self.report, f"原生对话框流程出错：{self.report.get('error')}")
        # pywebview 自己的文件夹对话框出错时会打一屏 traceback；这里必须一条都没有
        self.assertNotIn("Traceback", self.stderr, _tail(self.stderr))
        self.assertNotIn("Error invoking", self.stderr, _tail(self.stderr))

    def test_folder_picker_is_a_modal_dialog_of_the_main_window(self):
        self.assertTrue(self.report.get("folder_owner_is_main_window"), "对话框应以主窗口为所有者")
        self.assertEqual(self.report.get("folder_title"), "选择项目目录")

    def test_folder_picker_returns_the_chosen_folder_and_cancel_keeps_the_value(self):
        self.assertTrue(self.report.get("folder_closed"), "选好目录后对话框应关闭")
        self.assertTrue(self.report.get("cancel_keeps_value"), "取消后输入框应保持原值")

    def test_save_dialog_starts_with_the_default_name_and_writes_the_file(self):
        self.assertTrue(self.report.get("save_dialog_has_default_name"), "另存为对话框应预填文件名")
        self.assertTrue(self.report.get("save_closed"), "保存后对话框应关闭")
        self.assertIn("# REQ-001 用户登录", self.report.get("saved") or "", "导出的文件内容不对")
        toast = self.report.get("toast") or ""
        self.assertTrue(toast.startswith("已导出到 ") and toast.endswith("REQ-001-用户登录.md"), toast)
        self.assertIn("project-harness-native-", toast, "测试不应把文件写到临时目录以外的地方")

    def test_file_picker_is_a_native_open_dialog_of_the_main_window(self):
        self.assertTrue(self.report.get("file_picker_title"), "“添加文件”没有弹出系统文件对话框")
        self.assertTrue(self.report.get("file_picker_owner_is_main_window"), "文件对话框应以主窗口为所有者")

    def test_file_picker_multiselect_registers_files_with_virtual_prefix(self):
        self.assertTrue(self.report.get("file_picker_closed"), "多选文件后对话框应关闭")
        self.assertTrue(self.report.get("file_add_dialog_open"), "选完文件应打开“登记资料”对话框")
        self.assertEqual(
            self.report.get("file_add_vpaths"),
            ["产品资料/接口说明.md", "产品资料/需求说明.md"],
        )

    def test_cancel_file_picker_changes_nothing(self):
        self.assertTrue(self.report.get("file_picker_cancel_closed"), "取消文件对话框后应关闭")
        self.assertTrue(self.report.get("file_picker_cancel_no_add_dialog"), "取消不该弹出“登记资料”")
        self.assertTrue(self.report.get("file_picker_cancel_keeps_count"), "取消不该改变资料列表")

    def test_material_folder_picker_has_its_own_title_and_snapshots_folder(self):
        self.assertEqual(self.report.get("material_folder_title"), "选择要添加的资料文件夹")
        self.assertTrue(self.report.get("material_folder_owner_is_main_window"))
        self.assertTrue(self.report.get("material_folder_closed"), "选好资料文件夹后对话框应关闭")
        self.assertTrue(self.report.get("folder_add_dialog_open"), "选完文件夹应打开“登记资料”")
        self.assertEqual(
            self.report.get("folder_add_vpaths"),
            [
                "产品资料/接口说明.md", "产品资料/需求说明.md",
                "资料库/设计稿/readme.md", "资料库/设计稿/v1/logo.png",
            ],
        )

    def test_relocate_uses_the_native_file_picker(self):
        detail = {key: self.report.get(key) for key in (
            "missing_detected", "relocate_dialog_open", "relocate_browse_visible",
            "relocate_picker_closed", "relocate_path_filled", "relocate_saved", "problems",
        )}
        self.assertTrue(self.report.get("missing_detected"), "原文件移走后应实时显示缺失")
        self.assertTrue(self.report.get("relocate_dialog_open"), f"编辑资料对话框没有打开：{detail}")
        self.assertTrue(self.report.get("relocate_browse_visible"), f"窗口模式下「浏览…」应可见：{detail}")
        self.assertTrue(self.report.get("relocate_picker_closed"), f"重新定位对话框没有关闭：{detail}")
        self.assertTrue(self.report.get("relocate_path_filled"), f"选中的新路径没有填进输入框：{detail}")
        self.assertTrue(self.report.get("relocate_saved"), f"重新定位后应保存且不再显示缺失：{detail}")


@unittest.skipUnless(GUI_SKIP is None, GUI_SKIP or "")
class PersistenceTestCase(unittest.TestCase):
    """关掉窗口再打开：项目、工单和界面偏好都还在，因为它们全都存在同一个 SQLite 文件里。

    两个步骤各是一个子进程（真正的“重启”），运行期间 WebView2 的临时目录也各用各的，
    所以读回来的东西不可能来自浏览器存储或者上一个窗口的内存。
    """

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="project-harness-persist-"))
        cls.db_path = cls.work / "e2e.db"
        runs = {}
        for step in ("write", "read"):
            completed = _run([sys.executable, str(RUNNER), f"persist-{step}", str(cls.work)], timeout=180)
            line = next((entry for entry in reversed(completed.stdout.splitlines()) if entry.startswith("{")), "")
            runs[step] = {
                "returncode": completed.returncode,
                "stderr": completed.stderr,
                "report": json.loads(line) if line else {},
            }
        cls.runs = runs

    @classmethod
    def tearDownClass(cls):
        _remove_tree(cls.work)

    def test_both_windows_ran_without_errors(self):
        for step, run in self.runs.items():
            self.assertEqual(run["returncode"], 0,
                             f"{step}：运行器退出码 {run['returncode']}\n{_tail(run['stderr'])}")
            self.assertNotIn("error", run["report"], f"{step}：脚本出错：{run['report'].get('error')}")
            # 窗口关闭瞬间 pywebview 可能仍有一次收尾的 evaluate_js 打在已释放的 WebView2 上，
            # edgechromium 会 logger.exception 打出 ObjectDisposedException；只发生在 teardown，不算运行出错。
            # 其余 Traceback（不带该异常）仍然算失败。
            tracebacks = run["stderr"].count("Traceback (most recent call last)")
            dispose = sum(
                run["stderr"].count(token)
                for token in ("ObjectDisposedException", "无法访问已释放的对象")
            )
            self.assertLessEqual(
                tracebacks, dispose,
                f"{step}：stderr 里有与释放无关的 Traceback\n{_tail(run['stderr'])}",
            )

    def test_projects_and_work_items_survive_the_restart(self):
        written, read = self.runs["write"]["report"], self.runs["read"]["report"]
        self.assertEqual((written.get("projects"), written.get("refs")), (["关掉再打开"], ["REQ-001"]))
        self.assertEqual((read.get("projects"), read.get("refs")), (["关掉再打开"], ["REQ-001"]))
        self.assertEqual(read.get("selectedRef"), "REQ-001", "重开后列表里应显示这条工单")

    def test_preferences_survive_the_restart(self):
        written, read = self.runs["write"]["report"], self.runs["read"]["report"]
        self.assertNotEqual(written.get("theme"), written.get("initialTheme"), "测试前提：主题要和系统的相反")
        self.assertEqual(read.get("theme"), written.get("theme"))
        # 页面由本地服务按数据库里的设置生成，所以送来的时候主题就已经定好了
        self.assertEqual(read.get("servedTheme"), written.get("theme"))
        self.assertTrue(read.get("showArchived"), "“显示已归档的项目”应保持勾选")
        # 列表密度同样随页面下发，重开后不闪一下“舒适”
        self.assertEqual(written.get("density"), "compact")
        self.assertEqual((read.get("density"), read.get("servedDensity")), ("compact", "compact"))
        self.assertEqual(read.get("settings"), {
            "theme": written.get("theme"),
            "last_project": written.get("projectId"),
            "show_archived": "1",
            "density": "compact",
        })

    def test_everything_is_in_the_one_sqlite_file(self):
        conn = sqlite3.connect(self.db_path)
        try:
            names = [row[0] for row in conn.execute("SELECT name FROM projects")]
            titles = [row[0] for row in conn.execute("SELECT title FROM work_items")]
            settings = dict(conn.execute("SELECT key, value FROM settings"))
        finally:
            conn.close()
        self.assertEqual((names, titles), (["关掉再打开"], ["这条工单要一直在"]))
        self.assertEqual(settings, self.runs["read"]["report"].get("settings"))

    def test_nothing_is_kept_in_browser_storage(self):
        for step, run in self.runs.items():
            self.assertEqual(run["report"].get("browserStorage"), 0, step)


@unittest.skipUnless(GUI_SKIP is None, GUI_SKIP or "")
@unittest.skipUnless(sys.platform == "win32", "只在 Windows 上验证窗口启动")
class LaunchTestCase(unittest.TestCase):
    """走真正的入口启动：python main.py --db <临时库>。"""

    @classmethod
    def setUpClass(cls):
        # 测试进程自己先声明 DPI 感知，否则系统会把它量到的桌面 DPI 虚拟化成 96
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 已经设置过会返回错误码，忽略即可
        except (AttributeError, OSError):
            pass
        cls.user32 = ctypes.windll.user32
        cls.gdi32 = ctypes.windll.gdi32
        cls.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        cls.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        cls.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        cls.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        cls.user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        cls.user32.GetDpiForWindow.restype = wintypes.UINT
        cls.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        cls.user32.GetDC.restype = wintypes.HDC
        cls.user32.ReleaseDC.argtypes = [wintypes.HDC, wintypes.HDC]
        cls.gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
        cls.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        cls.user32.EnumWindows.argtypes = [cls.callback_type, wintypes.LPARAM]

    def _harness_windows(self):
        """当前标题为 project-harness 的可见顶层窗口。"""
        matches = []

        def visit(hwnd, _lparam):
            if not self.user32.IsWindowVisible(hwnd):
                return True
            title = ctypes.create_unicode_buffer(self.user32.GetWindowTextLengthW(hwnd) + 1)
            self.user32.GetWindowTextW(hwnd, title, len(title))
            if title.value == WINDOW_TITLE:
                matches.append(hwnd)
            return True

        self.user32.EnumWindows(self.callback_type(visit), 0)
        return matches

    def _new_window(self, existing, timeout):
        """等待一个启动之后才出现的窗口。

        不按进程号找：虚拟环境里的 python.exe 是转发用的启动器，它会再拉起一个子进程来跑
        真正的解释器，窗口属于那个子进程，不在我们拿到的 pid 名下。
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            fresh = [hwnd for hwnd in self._harness_windows() if hwnd not in existing]
            if fresh:
                return fresh[0]
            time.sleep(0.2)
        return None

    def test_window_opens_dpi_aware_and_closes_cleanly(self):
        tmp = Path(tempfile.mkdtemp(prefix="project-harness-launch-"))
        self.addCleanup(_remove_tree, tmp)
        db_path = tmp / "launch.db"
        existing = self._harness_windows()  # 之前跑过的窗口不该算数
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--db", str(db_path)], cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        try:
            hwnd = self._new_window(existing, timeout=40)
            self.assertIsNotNone(hwnd, "窗口没有出现")
            window_dpi = self.user32.GetDpiForWindow(hwnd)
            dc = self.user32.GetDC(0)
            desktop_dpi = self.gdi32.GetDeviceCaps(dc, LOGPIXELSX)
            self.user32.ReleaseDC(0, dc)
            time.sleep(1.0)  # 让页面完成首屏渲染再关
            self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            _, stderr = process.communicate(timeout=30)
        finally:
            if process.poll() is None:  # 没关掉就不能留着窗口占着数据库文件
                process.kill()
                process.communicate()

        self.assertEqual(process.returncode, 0, stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"Traceback", stderr, stderr.decode("utf-8", "replace"))
        self.assertEqual(
            window_dpi, desktop_dpi,
            f"窗口按 {window_dpi} DPI 渲染，桌面是 {desktop_dpi} DPI：高分屏缩放没有生效",
        )
        self.assertTrue(db_path.exists(), "数据库文件应被创建")
        # 应用不往别处存东西：关掉窗口后，数据目录里只剩数据库文件
        # （运行期间 WebView2 的临时目录被 pywebview 清掉了）
        self.assertEqual(
            sorted(entry.name for entry in tmp.iterdir()), ["launch.db"],
            "数据目录里不该留下数据库以外的文件",
            )


if __name__ == "__main__":
    unittest.main()
