#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""environment 探测模块的单元测试：Git / npm / openspec 是否安装、版本号、Windows .cmd 启动。"""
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

    def test_probe_tools_keeps_builtin_tools_in_order(self):
        found = {
            "git": "C:/Git/git.exe",
            "npm": "C:/node/npm.cmd",
            "openspec": "C:/node/openspec.cmd",
        }
        tools = environment.probe_tools(
            which=lambda name: found.get(name),
            run=lambda cmd: "1.2.3",
        )
        self.assertEqual([tool["key"] for tool in tools], ["git", "npm", "openspec"])
        self.assertEqual([tool["installed"] for tool in tools], [True, True, True])
        self.assertEqual(
            [tool["version"] for tool in tools], ["1.2.3", "1.2.3", "1.2.3"]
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
        self.assertEqual([tool["key"] for tool in tools], ["git", "npm", "openspec"])
        for tool in tools:
            self.assertIsInstance(tool["installed"], bool)
            self.assertIsInstance(tool["version"], str)
            self.assertIsInstance(tool["path"], str)
            self.assertIsInstance(tool["name"], str)


if __name__ == "__main__":
    unittest.main()
