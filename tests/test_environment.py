#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""environment 探测模块的单元测试：Git / npm / openspec / LeanSpec / Go / PHP / Java 是否安装、版本号、Windows .cmd 启动。"""
import unittest
from unittest import mock

from project_harness import environment


class ProbeToolTestCase(unittest.TestCase):
    def test_missing_tool_is_reported_as_not_installed(self):
        result = environment.probe_tool(
            environment.TOOLS[0], which=lambda name: None, run=lambda cmd: "不会调用"
        )
        self.assertEqual(
            result,
            {
                "key": "git",
                "name": "Git",
                "installed": False,
                "version": "",
                "path": "",
                "hint": environment.TOOLS[0]["hint"],
            },
        )

    def test_found_tool_reports_version_and_path(self):
        seen = []

        def run(cmd):
            seen.append(list(cmd))
            return "npm 10.9.9"

        result = environment.probe_tool(
            environment.TOOLS[1],
            which=lambda name: "C:/node/npm",
            run=run,
        )
        self.assertEqual(result["installed"], True)
        self.assertEqual(result["version"], "npm 10.9.9")
        self.assertEqual(result["path"], "C:/node/npm")
        self.assertEqual(seen, [["C:/node/npm", "--version"]])

    def test_windows_cmd_and_bat_are_launched_through_cmd(self):
        with mock.patch.object(environment.os, "name", "nt"):
            self.assertEqual(
                environment._command_for("C:/node/npm.cmd"),
                ["cmd", "/c", "C:/node/npm.cmd", "--version"],
            )
            self.assertEqual(
                environment._command_for("C:/tools/tool.BAT", ("-v",)),
                ["cmd", "/c", "C:/tools/tool.BAT", "-v"],
            )
        self.assertEqual(
            environment._command_for("C:/Git/cmd/git.exe"),
            ["C:/Git/cmd/git.exe", "--version"],
        )
        with mock.patch.object(environment.os, "name", "posix"):
            self.assertEqual(
                environment._command_for("C:/node/npm.cmd"),
                ["C:/node/npm.cmd", "--version"],
            )

    def test_go_and_java_use_their_own_version_commands(self):
        """Go 用 `go version`、Java 用 `java -version`，不能都按 --version 处理。"""
        seen = {}

        def run(cmd):
            seen[cmd[0]] = list(cmd)
            return "1.2.3"

        by_key = {tool["key"]: tool for tool in environment.TOOLS}
        environment.probe_tool(
            by_key["go"], which=lambda name: "C:/Go/bin/go.exe", run=run
        )
        environment.probe_tool(
            by_key["java"], which=lambda name: "C:/Java/bin/java.exe", run=run
        )
        self.assertEqual(seen["C:/Go/bin/go.exe"], ["C:/Go/bin/go.exe", "version"])
        self.assertEqual(seen["C:/Java/bin/java.exe"], ["C:/Java/bin/java.exe", "-version"])

    def test_version_falls_back_to_stderr_for_java(self):
        """java -version 把版本号打到 stderr，stdout 为空时要回落取 stderr。"""
        done = mock.Mock(returncode=0, stdout="", stderr='openjdk version "17.0.2" 2022-01-18\n')
        with mock.patch.object(environment.subprocess, "run", return_value=done):
            self.assertEqual(
                environment._run_version(["java", "-version"]),
                'openjdk version "17.0.2" 2022-01-18',
            )

    def test_version_skips_java_tool_options_notice(self):
        """带 JAVA_TOOL_OPTIONS 时首行是提示，版本号要跳过提示行取真正的那一行。"""
        done = mock.Mock(
            returncode=0,
            stdout="",
            stderr=(
                "Picked up JAVA_TOOL_OPTIONS: -Dfile.encoding=UTF-8\n"
                'openjdk version "17.0.2" 2022-01-18\n'
            ),
        )
        with mock.patch.object(environment.subprocess, "run", return_value=done):
            self.assertEqual(
                environment._run_version(["java", "-version"]),
                'openjdk version "17.0.2" 2022-01-18',
            )

    def test_leanspec_accepts_legacy_command_alias(self):
        """LeanSpec 官方新命令是 leanspec，旧版文档是 lean-spec；两个名字都要认。"""
        leanspec = next(tool for tool in environment.TOOLS if tool["key"] == "leanspec")
        for name in ("leanspec", "lean-spec"):
            with self.subTest(name=name):
                result = environment.probe_tool(
                    leanspec,
                    which=lambda candidate, hit=name: (
                        "C:/node/leanspec.cmd" if candidate == hit else None
                    ),
                    run=lambda cmd: "0.11.0",
                )
                self.assertTrue(result["installed"])
                self.assertEqual(result["path"], "C:/node/leanspec.cmd")
                self.assertEqual(result["version"], "0.11.0")

    def test_probe_tools_keeps_builtin_tools_in_order(self):
        found = {
            "git": "C:/Git/git.exe",
            "npm": "C:/node/npm.cmd",
            "openspec": "C:/node/openspec.cmd",
            "leanspec": "C:/node/leanspec.cmd",
        }
        tools = environment.probe_tools(
            which=lambda name: found.get(name),
            run=lambda cmd: "1.2.3",
        )
        self.assertEqual(
            [tool["key"] for tool in tools],
            ["git", "npm", "openspec", "leanspec", "go", "php", "java"],
        )
        self.assertEqual(
            [tool["installed"] for tool in tools],
            [True, True, True, True, False, False, False],
        )
        self.assertEqual(
            [tool["version"] for tool in tools],
            ["1.2.3", "1.2.3", "1.2.3", "1.2.3", "", "", ""],
        )

    def test_probe_tools_survives_missing_one_tool(self):
        tools = environment.probe_tools(
            which=lambda name: "C:/Git/git.exe" if name == "git" else None,
            run=lambda cmd: "git version 2.55.0",
        )
        by_key = {tool["key"]: tool for tool in tools}
        self.assertTrue(by_key["git"]["installed"])
        self.assertEqual(by_key["git"]["version"], "git version 2.55.0")
        self.assertFalse(by_key["npm"]["installed"])
        self.assertEqual(by_key["npm"]["path"], "")

    def test_live_probe_lists_all_tools_shape(self):
        # 不假设当前机器装没装：只检查列表结构齐全
        tools = environment.probe_tools()
        self.assertEqual(
            [tool["key"] for tool in tools],
            ["git", "npm", "openspec", "leanspec", "go", "php", "java"],
        )
        for tool in tools:
            self.assertIsInstance(tool["installed"], bool)
            self.assertIsInstance(tool["version"], str)
            self.assertIsInstance(tool["path"], str)
            self.assertIsInstance(tool["name"], str)


if __name__ == "__main__":
    unittest.main()
