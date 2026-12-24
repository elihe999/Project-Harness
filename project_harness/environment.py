#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机开发工具监测：Git、npm、openspec 有没有安装。

设置页「环境」分类的「环境监测」用：只看环境、不写设置、不改文件。
先用 `shutil.which` 在 PATH 里找可执行文件，再跑 `--version` 取版本号。
Windows 上 npm / openspec 是 `*.cmd`，CreateProcess 不认 .cmd，需要经 `cmd /c` 启动。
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
)


def _command_for(executable: str, args: Sequence[str] = ("--version",)) -> List[str]:
    """拼出能直接跑的探测命令：Windows 的 .cmd / .bat 交给 cmd /c。"""
    if os.name == "nt" and Path(executable).suffix.lower() in (".cmd", ".bat"):
        return ["cmd", "/c", executable, *args]
    return [executable, *args]


def _run_version(cmd: Sequence[str], timeout: int = 10) -> str:
    """跑一次 --version，成功返回首行输出（版本号）；失败或超时返回空串。"""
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
    lines = [line.strip() for line in (done.stdout or "").splitlines() if line.strip()]
    return lines[0][:120] if lines else ""


def probe_tool(
    tool: Dict[str, str],
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[[Sequence[str]], str]] = None,
) -> Dict[str, object]:
    """探测单个工具：PATH 里找不找得到、版本号是什么、可执行文件在哪。"""
    finder = which or shutil.which
    runner = run or _run_version
    executable = finder(tool["executable"])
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
        "version": runner(_command_for(executable)),
        "path": executable,
        "hint": tool["hint"],
    }


def probe_tools(
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[[Sequence[str]], str]] = None,
) -> List[Dict[str, object]]:
    """探测「环境监测」列出的全部工具（Git、npm）。"""
    return [probe_tool(tool, which=which, run=run) for tool in TOOLS]
