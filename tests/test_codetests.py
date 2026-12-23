#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codetests 的单元测试：扫目录、把测试对回源文件、解析 JUnit XML、真跑一遍。"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from project_harness import codetests


# 这台机器的解释器装了 pytest 没有：几处「真跑一遍」的用例都靠它决定跑不跑
HAS_PYTEST = subprocess.run(
    [sys.executable, "-m", "pytest", "--version"], capture_output=True
).returncode == 0


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sample_python(root: Path) -> None:
    write(root, "app/service.py", "def charge():\n    return 1\n")
    write(root, "app/unused.py", "def nothing():\n    return None\n")
    write(
        root,
        "tests/test_service.py",
        "from app import service\n\n\n"
        "def test_charge():\n    assert service.charge() == 1\n\n\n"
        "class TestEdge:\n"
        "    def test_zero(self):\n        assert True\n\n"
        "    def helper(self):\n        return 1\n",
    )
    write(
        root,
        "tests/test_lonely.py",
        "def test_detached():\n    assert True\n",
    )
    write(root, "tests/test_empty.py", "# 没有用例\n")


PHP_SOURCE = """<?php
namespace App;

class Bar
{
    public function charge(): int
    {
        return 1;
    }
}
"""

PHP_TEST = """<?php
use App\\Bar;
use PHPUnit\\Framework\\TestCase;

class BarTest extends TestCase
{
    public function testCharge(): void
    {
        $this->assertSame(1, (new Bar())->charge());
    }

    public function helper(): void
    {
    }
}
"""


class ScanTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        sample_python(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_python_tests_are_mapped_to_sources(self):
        data = codetests.scan(self.root)
        by_path = {entry["path"]: entry for entry in data["files"]}
        self.assertIn("app/service.py", by_path)
        entry = by_path["app/service.py"]
        self.assertEqual([test["name"] for test in entry["tests"]],
                         ["test_charge", "TestEdge::test_zero"])
        self.assertEqual(entry["test_files"], ["tests/test_service.py"])
        self.assertTrue(entry["tested"])
        # 没有 test_x.py 的源文件落到 untested 里
        self.assertIn("app/unused.py", data["untested"])

    def test_case_lines_point_at_the_test_file(self):
        data = codetests.scan(self.root)
        entry = next(item for item in data["files"] if item["path"] == "app/service.py")
        first = entry["tests"][0]
        self.assertEqual(first["file"], "tests/test_service.py")
        self.assertEqual(first["line"], 4)  # def test_charge 那一行
        self.assertEqual(first["kind"], "function")

    def test_test_file_without_source_is_kept_as_orphan(self):
        data = codetests.scan(self.root)
        orphans = {item["path"]: item for item in data["orphans"]}
        self.assertIn("tests/test_lonely.py", orphans)
        self.assertEqual([test["name"] for test in orphans["tests/test_lonely.py"]["tests"]],
                         ["test_detached"])
        self.assertTrue(orphans["tests/test_lonely.py"]["is_test_file"])

    def test_test_file_without_cases_is_ignored(self):
        data = codetests.scan(self.root)
        paths = [item["path"] for item in data["orphans"]]
        self.assertNotIn("tests/test_empty.py", paths)
        self.assertEqual(data["totals"]["test_files"], 3)

    def test_php_tests_use_basename_and_namespaces(self):
        write(self.root, "src/Bar.php", PHP_SOURCE)
        write(self.root, "tests/Unit/BarTest.php", PHP_TEST)
        data = codetests.scan(self.root)
        entry = next(item for item in data["files"] if item["path"] == "src/Bar.php")
        self.assertEqual(entry["lang"], "php")
        self.assertEqual([test["name"] for test in entry["tests"]], ["testCharge"])

    def test_noisy_directories_are_skipped(self):
        write(self.root, "vendor/acme/lib.php", "<?php\n")
        write(self.root, "vendor/acme/LibTest.php", "<?php\nclass LibTest {}\n")
        write(self.root, "node_modules/pkg/test_x.py", "def test_x():\n    pass\n")
        write(self.root, "__pycache__/test_x.py", "def test_x():\n    pass\n")
        data = codetests.scan(self.root)
        every = [entry["path"] for entry in data["files"]] + data["untested"]
        self.assertFalse([path for path in every if path.startswith(("vendor/", "node_modules/", "__pycache__/"))])

    def test_counts_add_up(self):
        data = codetests.scan(self.root)
        totals = data["totals"]
        self.assertEqual(totals["tested"], len(data["files"]))
        self.assertEqual(totals["sources"], totals["tested"] + totals["untested"])
        self.assertEqual(totals["tests"], 3)  # test_charge / TestEdge::test_zero / test_detached

    def test_missing_directory_says_so(self):
        with self.assertRaises(codetests.CodeTestError):
            codetests.scan(self.root / "nope")


class ParseJunitTestCase(unittest.TestCase):
    PYTEST = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="tests.test_demo" tests="3" failures="1" skipped="1">
    <testcase classname="tests.test_demo" name="test_ok" time="0.012"/>
    <testcase classname="tests.test_demo" name="test_bad" time="0.5">
      <failure message="assert 1 == 2">traceback...</failure>
    </testcase>
    <testcase classname="tests.test_demo" name="test_skip" time="0.001">
      <skipped message="no db"/>
    </testcase>
  </testsuite>
</testsuites>
"""

    PHPUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="tests/Unit/BarTest.php">
    <testcase name="testCharge" class="App\\Tests\\BarTest" classname="App\\Tests\\BarTest" time="0.010"/>
    <testcase name="testBoom" class="App\\Tests\\BarTest" classname="App\\Tests\\BarTest" time="0.020">
      <error type="RuntimeException">boom</error>
    </testcase>
  </testsuite>
</testsuites>
"""

    def test_pytest_report(self):
        cases = codetests.parse_junit(self.PYTEST)
        self.assertEqual([case["status"] for case in cases], ["passed", "failed", "skipped"])
        self.assertEqual(cases[1]["name"], "tests.test_demo::test_bad")
        self.assertEqual(cases[1]["message"], "assert 1 == 2")
        self.assertEqual(cases[0]["duration"], 0.01)
        summary = codetests.summarize(cases)
        self.assertEqual((summary["total"], summary["passed"], summary["failed"], summary["skipped"]),
                         (3, 1, 1, 1))

    def test_phpunit_report(self):
        cases = codetests.parse_junit(self.PHPUNIT)
        self.assertEqual([case["status"] for case in cases], ["passed", "failed"])
        self.assertEqual(cases[1]["message"], "boom")
        self.assertTrue(cases[0]["name"].endswith("::testCharge"))

    def test_garbage_is_not_fatal(self):
        self.assertEqual(codetests.parse_junit(""), [])
        self.assertEqual(codetests.parse_junit("not xml"), [])


class SkipTempDirTestCase(unittest.TestCase):
    """tmpXXXXXXXX 是 tempfile 留下的垃圾，不该被当成项目代码。"""

    def test_tmp_dirs_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "app/real.py", "x = 1\n")
            write(root, "tmpabcd1234/repo/tests/test_x.py", "def test_a():\n    assert True\n")
            write(root, "tmp/keep.py", "y = 2\n")
            data = codetests.scan(root)
        untested = data["untested"]
        self.assertIn("app/real.py", untested)
        self.assertIn("tmp/keep.py", untested)       # 名字就叫 tmp 的目录是用户的，照扫
        self.assertFalse(any(path.startswith("tmpabcd1234/") for path in untested))
        self.assertFalse(data["orphans"])            # 里面那个 test_x.py 也不该冒出来


class RunnerHintTestCase(unittest.TestCase):
    """设置页手填的解释器：带空格要拆对，填了就先试，试不出来还能回落到自动探测。"""

    def test_split_cmd_keeps_quoted_path_together(self):
        self.assertEqual(
            codetests._split_cmd(r'"C:\Program Files\Python\python.exe" -X'),
            [r"C:\Program Files\Python\python.exe", "-X"],
        )
        self.assertEqual(codetests._split_cmd("  py -3.12  "), ["py", "-3.12"])
        self.assertEqual(codetests._split_cmd(""), [])

    @unittest.skipUnless(HAS_PYTEST, "这台机器没有 pytest")
    def test_detect_runners_prefers_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = codetests.detect_runners(tmp, refresh=True, python=sys.executable)
        self.assertEqual(runner.pytest, [sys.executable, "-m", "pytest"])

    def test_detect_runners_survives_bad_hint(self):
        """填错路径不能把本来能用的自动探测也带坏。"""
        with tempfile.TemporaryDirectory() as tmp:
            runner = codetests.detect_runners(
                tmp, refresh=True, python=r"C:\nope\python.exe", phpunit=r"C:\nope\phpunit"
            )
        self.assertTrue(runner.phpunit is None or isinstance(runner.phpunit, list))

    def test_phpunit_hint_shapes(self):
        self.assertEqual(codetests._phpunit_from(["a.bat"], ""), ["cmd", "/c", "a.bat"])
        self.assertEqual(codetests._phpunit_from(["p.phar"], r"C:\php.exe"),
                         [r"C:\php.exe", "p.phar"])
        self.assertEqual(codetests._phpunit_from(["vendor/bin/phpunit"], ""),
                         ["vendor/bin/phpunit"])
        # 已经是完整命令时原样用，别再套一层
        self.assertEqual(codetests._phpunit_from(["php", "p.phar"], ""), ["php", "p.phar"])

    def test_refresh_ignores_cached_probe(self):
        """refresh=True 必须真的重新探测，不能被上一次「没找到」的缓存挡住（自动识别按钮靠它）。"""
        with tempfile.TemporaryDirectory() as tmp:
            key = (str(Path(tmp).resolve()), "pytest", "")
            codetests._PROBED[key] = None
            try:
                with mock.patch.object(codetests, "_python_exes", return_value=[["fake-python"]]), \
                     mock.patch.object(codetests, "_probe", side_effect=lambda cmd, cwd=None, timeout=20:
                                       list(cmd)[:2] == ["fake-python", "-m"]):
                    runner = codetests.detect_runners(tmp, refresh=True)
            finally:
                codetests._PROBED.pop(key, None)
        self.assertEqual(runner.pytest, ["fake-python", "-m", "pytest"])


class ProbeEnvironmentTestCase(unittest.TestCase):
    """设置页「自动识别」：探测本机环境并给出能直接填回设置的值。"""

    def test_reports_commands_that_can_be_filled_back(self):
        runner = codetests.Runner(
            pytest=["C:\\Program Files\\Python\\python.exe", "-m", "pytest"],
            phpunit=["cmd", "/c", "C:\\code\\demo\\vendor\\bin\\phpunit.bat"],
            python="C:\\Program Files\\Python\\python.exe",
            php="C:\\php\\php.exe",
        )
        versions = {
            "python": "Python 3.14.3",
            "pytest": "pytest 9.0.3",
            "php": "PHP 8.3.36 (cli) (built: Oct 20 2026)",
            "phpunit": "PHPUnit 11.5.0 by Sebastian Bergmann",
        }

        def fake_version(cmd, cwd=None, timeout=20):
            joined = " ".join(cmd)
            if "-m pytest" in joined:
                return versions["pytest"]
            if joined.endswith("phpunit.bat --version"):
                return versions["phpunit"]
            if joined.endswith("php --version"):
                return versions["php"]
            return versions["python"]

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(codetests, "detect_runners", return_value=runner), \
                 mock.patch.object(codetests, "_version_text", side_effect=fake_version):
                data = codetests.probe_environment(tmp)
        # 带空格的解释器路径要加引号，才能被设置页的调度原样拆回来
        self.assertEqual(data["python"]["command"], '"C:\\Program Files\\Python\\python.exe"')
        self.assertEqual(data["python"]["version"], "Python 3.14.3")
        self.assertEqual(data["python"]["pytest"], "pytest 9.0.3")
        # .bat 的 cmd /c 包装不填进设置：那里只写路径本身
        self.assertEqual(data["phpunit"]["command"], "C:\\code\\demo\\vendor\\bin\\phpunit.bat")
        self.assertEqual(data["php"]["command"], "C:\\php\\php.exe")

    def test_phar_phpunit_is_filled_without_the_php_prefix(self):
        runner = codetests.Runner(phpunit=["C:\\php\\php.exe", "C:\\demo\\phpunit.phar"],
                                  php="C:\\php\\php.exe")
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(codetests, "detect_runners", return_value=runner), \
                 mock.patch.object(codetests, "_version_text", return_value="PHPUnit 11.5.0"):
                data = codetests.probe_environment(tmp)
        self.assertEqual(data["phpunit"]["command"], "C:\\demo\\phpunit.phar")
        self.assertIsNone(data["python"])

    def test_nothing_found_reports_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(codetests, "detect_runners", return_value=codetests.Runner()):
                data = codetests.probe_environment(tmp)
        self.assertEqual(data, {"python": None, "php": None, "phpunit": None})

    def test_command_text_quotes_only_when_needed(self):
        self.assertEqual(codetests._command_text(["py", "-3"]), "py -3")
        self.assertEqual(codetests._command_text(["C:\\Program Files\\py.exe", "-3"]),
                         '"C:\\Program Files\\py.exe" -3')


class RunTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_without_runner_it_says_what_to_install(self):
        write(self.root, "calc.py", "def add(a, b):\n    return a + b\n")
        write(self.root, "test_calc.py", "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
        result = codetests.run(self.root, ["test_calc.py"], runner=codetests.Runner())
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("pytest", result["message"])
        self.assertEqual(result["summary"]["total"], 0)

    def test_missing_test_files_are_rejected(self):
        write(self.root, "calc.py", "x = 1\n")
        with self.assertRaises(codetests.CodeTestError):
            codetests.run(self.root, ["test_nope.py"], runner=codetests.Runner())

    def test_non_test_files_are_rejected(self):
        write(self.root, "notes.txt", "hi\n")
        with self.assertRaises(codetests.CodeTestError):
            codetests.run(self.root, ["notes.txt"], runner=codetests.Runner())

    @unittest.skipUnless(
        subprocess.run([sys.executable, "-m", "pytest", "--version"], capture_output=True).returncode == 0,
        "这个解释器没装 pytest",
    )
    def test_real_pytest_run_reports_pass_and_fail(self):
        write(self.root, "calc.py", "def add(a, b):\n    return a + b\n")
        write(
            self.root,
            "test_calc.py",
            "from calc import add\n\n"
            "def test_add():\n    assert add(1, 2) == 3\n\n"
            "def test_wrong():\n    assert add(1, 2) == 4\n",
        )
        runner = codetests.Runner(pytest=[sys.executable, "-m", "pytest"])
        result = codetests.run(self.root, ["test_calc.py"], runner=runner, timeout=120)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["summary"]["total"], 2)
        self.assertEqual(result["summary"]["failed"], 1)
        names = [case["name"] for case in result["cases"]]
        self.assertTrue(any(name.endswith("::test_wrong") for name in names))
        self.assertIn("--junitxml", result["command"])
        self.assertTrue(result["output"])

    @unittest.skipUnless(
        subprocess.run([sys.executable, "-m", "pytest", "--version"], capture_output=True).returncode == 0,
        "这个解释器没装 pytest",
    )
    def test_green_run_is_passed(self):
        write(self.root, "calc.py", "def add(a, b):\n    return a + b\n")
        write(self.root, "test_calc.py", "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
        runner = codetests.Runner(pytest=[sys.executable, "-m", "pytest"])
        result = codetests.run(self.root, ["test_calc.py"], runner=runner, timeout=120)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["summary"], {"total": 1, "passed": 1, "failed": 0, "skipped": 0})


if __name__ == "__main__":
    unittest.main()
