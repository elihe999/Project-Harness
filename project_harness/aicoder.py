#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动 vibe coding：检测本机 AI 开发命令行工具、拼提示词、在项目目录里启动它。

只做三件事，且都是纯本地、可被单测替换的：
- probe_tools：用 shutil.which 在 PATH 里找可执行文件，再跑一次 --version 取版本；
- build_prompt：把工单的编号、名称、功能描述与验收标准拼成一段提示词；
- launch：以项目目录为工作目录，在一个新的终端窗口里启动选中的工具并带上提示词。

不接收前端传来的任意命令：工具只能从 CODING_TOOLS 白名单里选，命令与参数都由这里决定。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

# Windows 下单独开一个控制台窗口看不隐藏；非 Windows 平台这两个常量都是 0
_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# 要检测/支持的 AI 开发命令行工具。以后加一个工具只需要在这里补一条：
#   executable  —— PATH 里的命令名；
#   prompt_args —— 启动参数模板，{prompt} 会被替换成真正的提示词；
#   interactive —— 是否进入常驻交互界面（只用于展示说明，不影响启动方式）。
CODING_TOOLS: tuple = (
    {
        "key": "opencode",
        "name": "opencode",
        "executable": "opencode",
        "prompt_args": ("--prompt", "{prompt}"),
        "interactive": True,
        # opencode 的 TUI 把 --prompt 里的换行当成回车，只会把第一行当首条消息发出去，
        # 所以展开提示词前要先把多行压成一行，整段作为一条消息交过去。
        "join_prompt_lines": True,
        "hint": "opencode 交互式终端：带首条提示词进入会话，可继续对话与确认。",
    },
    {
        "key": "claude",
        "name": "Claude Code",
        "executable": "claude",
        "prompt_args": ("{prompt}",),
        "interactive": True,
        "hint": "Anthropic 的命令行编程助手，带着首条提示词进入会话。",
    },
    {
        "key": "cursor",
        "name": "Cursor CLI",
        # Cursor 的命令行 agent 可执行文件是 cursor-agent（GUI 版的 cursor 命令不能带提示词）。
        "executable": "cursor-agent",
        "prompt_args": ("{prompt}",),
        "interactive": True,
        "hint": "Cursor 官方命令行 AI 助手，带着首条提示词进入会话。",
    },
    {
        "key": "codex",
        "name": "OpenAI Codex",
        "executable": "codex",
        "prompt_args": ("{prompt}",),
        "interactive": True,
        "hint": "OpenAI 的命令行编程助手。",
    },
    {
        "key": "gemini",
        "name": "Gemini CLI",
        "executable": "gemini",
        "prompt_args": ("{prompt}",),
        "interactive": True,
        "hint": "Google 的命令行编程助手。",
    },
    {
        "key": "aider",
        "name": "Aider",
        "executable": "aider",
        "prompt_args": ("--message", "{prompt}"),
        "interactive": False,
        "hint": "开源命令行结对编程工具，--message 直接下一条指令。",
    },
    {
        "key": "atomcode",
        "name": "AtomCode",
        "executable": "atomcode",
        # AtomCode 的 TUI 没有「带首条提示词进入会话」的参数，--prompt/-p 是非交互模式，
        # 单次执行并把回复写到 stdout，所以和 aider 一样按一次性工具配置。
        "prompt_args": ("--prompt", "{prompt}"),
        "interactive": False,
        "hint": "AtomCode 命令行 AI 助手，--prompt 非交互执行一次并输出结果。",
    },
    {
        "key": "dsh",
        "name": "DeepSeek Harness",
        "executable": "dsh",
        # launcher 层 flag（--profile）必须在应用参数之前：headless profile 跑一次性任务，
        # 任务文本就是命令行剩余部分，跑完把最终回复写到 stdout 退出（无交互追问界面）。
        "prompt_args": ("--profile", "headless", "{prompt}"),
        "interactive": False,
        "hint": "DeepSeek Harness 命令行，--profile headless 一次性执行任务并输出结果。",
    },
    {
        "key": "antigravity",
        "name": "Antigravity",
        "executable": "agy",
        # agy 的 --prompt 是 --print 的别名：非交互跑一次就把回复打到 stdout。
        # 带首条提示词进入交互会话要用 --prompt-interactive（-i），两者互斥。
        "prompt_args": ("--prompt-interactive", "{prompt}"),
        "interactive": True,
        "hint": "Google Antigravity 命令行，--prompt-interactive 带首条提示词进入交互会话。",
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
    tool: Dict[str, object],
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[[Sequence[str]], str]] = None,
) -> Dict[str, object]:
    """探测单个工具：PATH 里找不找得到、版本号是什么、可执行文件在哪。"""
    finder = which or shutil.which
    runner = run or _run_version
    executable = finder(str(tool["executable"]))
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
    """探测全部受支持的 AI 开发工具，顺序与 CODING_TOOLS 一致。"""
    return [probe_tool(tool, which=which, run=run) for tool in CODING_TOOLS]


def find_tool(key: str) -> Optional[Dict[str, object]]:
    """按 key 找工具定义，找不到返回 None。"""
    return next((tool for tool in CODING_TOOLS if tool["key"] == key), None)


def _clean(value: object) -> str:
    return str(value or "").strip()


def build_prompt(item) -> str:
    """用工单的编号、名称、功能描述与第二段正文（验收标准 / 期望结果）拼出提示词。

    两段正文的标题随工单类型变化（需求是「需求描述 / 验收标准」，缺陷是「缺陷描述 / 期望结果」），
    所以标题取工单自带的 detail_titles，代码里不写死某一种类型的说法。
    """
    ref = _clean(getattr(item, "ref", ""))
    title = _clean(getattr(item, "title", ""))
    description = _clean(getattr(item, "description", ""))
    outcome = _clean(getattr(item, "outcome", ""))
    detail_title, extra_title = "描述", "验收标准"
    titles = getattr(item, "detail_titles", None)
    if titles:
        detail_title, extra_title = titles

    heading = f"{ref} {title}".strip()
    parts = [f"请按下面的工单完成开发：\n工单：{heading}"]
    if description:
        parts.append(f"{detail_title}：\n{description}")
    if outcome:
        parts.append(f"{extra_title}：\n{outcome}")
    return "\n\n".join(parts)


def _build_argv(exe: str, args: Sequence[str], prompt: str) -> List[str]:
    """把 prompt_args 模板展开成最终参数，{prompt} 替换成提示词。"""
    expanded = [prompt if token == "{prompt}" else token for token in args]
    return [exe, *expanded]


def _expand_prompt(tool: Dict[str, object], prompt: str) -> str:
    """按工具要求处理提示词。

    有的 TUI（如 opencode）把命令行参数里的换行当成回车，只会把第一行当首条消息发出去，
    后面几行丢失。给这类工具标了 join_prompt_lines，这里就把多行折叠成一行再交给它。
    """
    if tool.get("join_prompt_lines"):
        return " ".join(prompt.split())
    return prompt


def resolve(
    tool_key: str,
    prompt: str,
    which: Optional[Callable[[str], Optional[str]]] = None,
) -> Dict[str, object]:
    """校验工具与提示词，返回可直接启动的 exe + argv（不检查项目目录）。"""
    tool = find_tool(tool_key)
    if tool is None:
        return {"ok": False, "error": "未知的 AI 开发工具", "kind": "validation"}
    text = _clean(prompt)
    if not text:
        return {"ok": False, "error": "提示词是空的，没法启动", "kind": "validation"}
    finder = which or shutil.which
    exe = finder(str(tool["executable"]))
    if not exe:
        return {
            "ok": False,
            "error": f"没有检测到 {tool['name']}，请先安装它并确认在 PATH 里",
            "kind": "not_found",
        }
    argv = _build_argv(exe, tool["prompt_args"], _expand_prompt(tool, text))  # type: ignore[arg-type]
    return {"ok": True, "tool": tool, "exe": exe, "argv": argv}


def _popen(exe: str, args: Sequence[str], cwd: Path) -> None:
    """在新终端窗口里启动工具。

    - .exe 直接 Popen（新控制台），参数原样传，提示词里的换行也能保住；
    - .cmd / .bat 交给 `cmd /k`（CreateProcess 不认这些脚本），并把提示词压成一行，
      免得换行把命令行截断；`/k` 让工具跑完后窗口不立刻消失，用户还能看到输出。
    """
    if os.name == "nt":
        if Path(exe).suffix.lower() in (".cmd", ".bat"):
            flat = [" ".join(str(arg).splitlines()) if isinstance(arg, str) else arg for arg in args]
            subprocess.Popen(["cmd", "/k", exe, *flat], cwd=str(cwd), creationflags=_NEW_CONSOLE)
            return
        subprocess.Popen([exe, *args], cwd=str(cwd), creationflags=_NEW_CONSOLE)
        return
    subprocess.Popen([exe, *args], cwd=str(cwd))


def launch(
    tool_key: str,
    project_path: str,
    prompt: str,
    which: Optional[Callable[[str], Optional[str]]] = None,
    popen: Optional[Callable[[str, Sequence[str], Path], None]] = None,
) -> Dict[str, object]:
    """在项目目录里启动选中的工具并带上提示词（外部终端窗口）。

    失败一律用 {ok: False, error, kind} 表达，不抛异常；调用方（bridge）原样回给前端。
    """
    path = _clean(project_path)
    root = Path(path).expanduser()
    if not path or not root.is_dir():
        return {"ok": False, "error": "项目目录不存在，去项目设置里改一下路径", "kind": "info"}
    resolved = resolve(tool_key, prompt, which=which)
    if not resolved["ok"]:
        return resolved
    argv = resolved["argv"]
    runner = popen or _popen
    try:
        runner(argv[0], argv[1:], root)  # type: ignore[index]
    except OSError as exc:
        return {"ok": False, "error": f"启动失败：{exc}", "kind": "io"}
    return {"ok": True, "tool": tool_key, "command": resolved["exe"], "cwd": str(root)}