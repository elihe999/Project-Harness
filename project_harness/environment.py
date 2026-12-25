#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机开发工具监测：Git、npm、openspec、LeanSpec、Go、PHP、Java 有没有安装。

设置页「环境」分类的「环境监测」用：只看环境、不写设置、不改文件。
先用 `shutil.which` 在 PATH 里找可执行文件，再跑版本命令取版本号
（多数工具是 `--version`，Go 用 `go version`，Java 用 `java -version`）。
Windows 上 npm / openspec / leanspec 是 `*.cmd`，CreateProcess 不认 .cmd，需要经 `cmd /c` 启动。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

# Windows 下不要弹出控制台窗口；非 Windows 平台上该常量为 0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# 要监测的工具。以后加一项（比如 node / docker）只要在这里补一条
TOOLS: tuple = (
    {
        "key": "git",
        "name": "Git",
        "executable": "git",
        "hint": "版本控制命令行，克隆仓库、提交与拉取都要用到。",
    },
    {
        "key": "npm",
        "name": "npm",
        "executable": "npm",
        "hint": "Node.js 包管理器，安装前端依赖、运行前端脚本都要用到。",
    },
    {
        "key": "openspec",
        "name": "OpenSpec",
        "executable": "openspec",
        "hint": "规格驱动开发命令行工具，生成规格、校验变更时要用到。",
    },
    {
        "key": "leanspec",
        "name": "LeanSpec",
        "executable": "leanspec",
        # 旧版文档里的命令名是 lean-spec，两种都认
        "aliases": ("lean-spec",),
        "hint": "轻量级规格驱动开发工具（leanspec，旧命令名 lean-spec），管理 specs、看板与 MCP 时要用到。",
    },
    {
        "key": "go",
        "name": "Go",
        "executable": "go",
        "hint": "Go 语言工具链，编译运行 Go 程序、执行 go test 都要用到。",
        # go 没有 --version，只有 go version
        "args": ("version",),
    },
    {
        "key": "php",
        "name": "PHP",
        "executable": "php",
        "hint": "PHP 解释器，运行 PHP 脚本、执行 PHPUnit 都要用到。",
    },
    {
        "key": "java",
        "name": "Java",
        "executable": "java",
        "hint": "Java 运行时，运行 JVM 程序与构建 Java 项目都要用到。",
        # java -version 把版本号打到 stderr
        "args": ("-version",),
    },
)


def _command_for(executable: str, args: Sequence[str] = ("--version",)) -> List[str]:
    """拼出能直接跑的探测命令：Windows 的 .cmd / .bat 交给 cmd /c。"""
    if os.name == "nt" and Path(executable).suffix.lower() in (".cmd", ".bat"):
        return ["cmd", "/c", executable, *args]
    return [executable, *args]


def _run_version(cmd: Sequence[str], timeout: int = 10) -> str:
    """跑一次版本命令，成功返回首行输出（版本号）；失败或超时返回空串。

    多数工具把版本打到 stdout，但 `java -version` 打到 stderr，所以 stdout 为空时
    再回落到 stderr，否则 Java 的版本号会永远显示成「版本未知」。
    """
    try:
        done = subprocess.run(
            list(cmd),
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    for stream in (done.stdout, done.stderr):
        for line in (stream or "").splitlines():
            line = line.strip()
            if not line:
                continue
            # 有的环境会先打一行 JVM 参数提示，真正的版本号在下一行，跳过它
            if line.startswith("Picked up JAVA_TOOL_OPTIONS"):
                continue
            return line[:120]
    return ""


def probe_tool(
    tool: Dict[str, str],
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[[Sequence[str]], str]] = None,
) -> Dict[str, object]:
    """探测单个工具：PATH 里找不找得到（含旧别名）、版本号是什么、可执行文件在哪。"""
    finder = which or shutil.which
    runner = run or _run_version
    executable = None
    for name in (tool["executable"], *tool.get("aliases", ())):
        executable = finder(name)
        if executable:
            break
    if not executable:
        return {
            "key": tool["key"],
            "name": tool["name"],
            "installed": False,
            "version": "",
            "path": "",
            "hint": tool["hint"],
        }
    return {
        "key": tool["key"],
        "name": tool["name"],
        "installed": True,
        "version": runner(_command_for(executable, tool.get("args", ("--version",)))),
        "path": executable,
        "hint": tool["hint"],
    }


def probe_tools(
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[[Sequence[str]], str]] = None,
) -> List[Dict[str, object]]:
    """探测「环境监测」列出的全部工具（Git、npm、openspec、LeanSpec、Go、PHP、Java）。"""
    return [probe_tool(tool, which=which, run=run) for tool in TOOLS]
