#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行入口的单元测试（不启动界面）。"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from project_harness import __version__
from project_harness.cli import build_parser, default_db_path, main, webview_data_dir
from project_harness.storage import Store


class DefaultDbPathTest(unittest.TestCase):
    def test_uses_appdata_when_available(self):
        appdata = os.path.join("C:", "Users", "x", "AppData", "Roaming")
        with mock.patch.dict(os.environ, {"APPDATA": appdata}, clear=True):
            self.assertEqual(
                default_db_path(), Path(appdata) / "project-harness" / "projects.db"
            )

    def test_falls_back_to_home_directory(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": "C:/Users/x"}, clear=True):
            self.assertEqual(default_db_path(), Path.home() / ".project-harness" / "projects.db")

    def test_env_override_wins(self):
        env = {"APPDATA": "C:/ignored", "PROJECT_HARNESS_DB": "D:/data/harness.db"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(default_db_path(), Path("D:/data/harness.db"))


class ParserTest(unittest.TestCase):
    def test_db_is_optional(self):
        self.assertIsNone(build_parser().parse_args([]).db)
        self.assertEqual(build_parser().parse_args(["--db", "x.db"]).db, "x.db")

    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as context:
            build_parser().parse_args(["--version"])
        self.assertEqual(context.exception.code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_window_mode_is_the_default(self):
        args = build_parser().parse_args([])
        self.assertFalse(args.serve)
        self.assertFalse(args.debug)
        self.assertEqual(args.port, 8765)

    def test_serve_port_and_debug(self):
        args = build_parser().parse_args(["--serve", "--port", "9000", "--debug"])
        self.assertTrue(args.serve)
        self.assertTrue(args.debug)
        self.assertEqual(args.port, 9000)


class WebViewDataDirTest(unittest.TestCase):
    def test_stored_beside_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "data" / "harness.db") as store:
                self.assertEqual(webview_data_dir(store), Path(tmp) / "data" / "webview")

    def test_in_memory_database_uses_the_temporary_directory(self):
        # 内存库没有“旁边”：不能把 WebView2 的数据丢进当前工作目录
        with Store(":memory:") as store:
            self.assertEqual(
                webview_data_dir(store),
                Path(tempfile.gettempdir()) / "project-harness" / "webview",
            )


class MainTest(unittest.TestCase):
    def test_missing_pywebview_is_reported_without_a_traceback(self):
        # 让 pywebview 导入失败，模拟没装它的 Python
        err = io.StringIO()
        with mock.patch.dict(sys.modules, {"webview": None}), contextlib.redirect_stderr(err):
            self.assertEqual(main(["--db", ":memory:"]), 1)
        message = err.getvalue()
        self.assertIn("pywebview", message)
        self.assertIn("requirements.txt", message)
        self.assertIn("--serve", message)
        self.assertNotIn("Traceback", message)

    def test_serve_runs_the_browser_mode_without_pywebview(self):
        captured = {}

        def fake_serve(api, port):
            captured["mode"] = api.app_info()["mode"]
            captured["port"] = port
            captured["path"] = Path(api.app_info()["db_path"])
            return 7

        with mock.patch.dict(sys.modules, {"webview": None}), \
                mock.patch("project_harness.webapp.serve", side_effect=fake_serve):
            code = main(["--db", ":memory:", "--serve", "--port", "9123"])
        self.assertEqual(code, 7)
        self.assertEqual(captured, {"mode": "browser", "port": 9123, "path": Path(":memory:")})

    def test_unopenable_database_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not-a-directory"
            blocker.write_text("file", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                # 把文件当目录用，创建数据库必然失败
                code = main(["--db", str(blocker / "sub" / "data.db")])
        self.assertEqual(code, 1)
        self.assertIn("无法打开数据库", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class StartupLogTest(unittest.TestCase):
    """pythonw 下没有 stdout / stderr：要接到 launcher.log，别让问题悄无声息。"""

    def test_no_console_is_redirected_to_launcher_log(self):
        import main as launcher

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"APPDATA": tmp}), \
                mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            launcher.attach_startup_log()
            stream = sys.stdout
            self.assertIsNotNone(stream)
            print("写进日志的一行")
            stream.flush()
            stream.close()  # 收尾：不留未关闭的文件
            content = (Path(tmp) / "project-harness" / "launcher.log").read_text(encoding="utf-8")
        self.assertIn("启动", content)
        self.assertIn("写进日志的一行", content)

    def test_console_run_leaves_the_log_alone(self):
        import main as launcher

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"APPDATA": tmp}):
            launcher.attach_startup_log()
            self.assertFalse((Path(tmp) / "project-harness" / "launcher.log").exists())

    def test_log_path_follows_the_app_data_directory(self):
        import main as launcher

        with mock.patch.dict(os.environ, {"APPDATA": "C:/Users/x/AppData/Roaming"}, clear=True):
            self.assertEqual(
                launcher.startup_log_path(),
                Path("C:/Users/x/AppData/Roaming") / "project-harness" / "launcher.log",
            )


if __name__ == "__main__":
    unittest.main()