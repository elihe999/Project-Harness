#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内嵌终端：用 Windows 的 ConPTY（pywinpty）起一个真正的伪终端，供前端 xterm.js 显示与输入。

为什么需要它：如果用普通管道（subprocess.PIPE）接管子进程，AI CLI 会用 isatty() 判断出
“这不是终端”，自动降级成非交互模式。把子进程挂在一个伪终端上，它才会当成真终端，
进入可交互的 TUI；而软件握有伪终端的主端，就能自己读输出、写输入。

只在 Windows 上可用；pywinpty 没装或不是 Windows 时 available() 返回 False，调用方据此降级。
每个会话一个后台线程把主端读到的内容攒进缓冲区，前端轮询 drain() 取增量。
"""
from __future__ import annotations

import os
import threading
from typing import List, Optional, Sequence, Tuple

try:  # 只有 Windows + 装了 pywinpty 才可用；缺了也不该让整个应用起不来
    import winpty  # type: ignore
except Exception:  # pragma: no cover - 非 Windows / 未安装
    winpty = None


def available() -> bool:
    """当前环境能不能用内嵌终端（Windows + pywinpty）。"""
    return os.name == "nt" and winpty is not None


class TerminalError(Exception):
    """启动内嵌终端失败（比如伪终端建不起来）。"""


class TermSession:
    """一个伪终端会话：后台线程持续读主端，write() 写主端，drain() 取走已缓存的输出。"""

    def __init__(self, proc, cols: int = 120, rows: int = 30) -> None:
        self._proc = proc
        self._cols = cols
        self._rows = rows
        self._buffer: List[str] = []
        self._lock = threading.Lock()
        self._alive = True
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        proc = self._proc
        while True:
            try:
                data = proc.read(4096)
            except EOFError:
                break
            except Exception:  # 进程被杀、句柄失效等，一律当作会话结束
                break
            if not data:
                break
            if isinstance(data, bytes):
                data = data.decode("utf-8", "replace")
            with self._lock:
                self._buffer.append(data)
        with self._lock:
            self._alive = False

    def drain(self) -> Tuple[str, bool]:
        """取走截至此刻累计的输出，并返回会话是否还活着。"""
        with self._lock:
            data = "".join(self._buffer)
            self._buffer.clear()
            alive = self._alive
        return data, alive

    @property
    def alive(self) -> bool:
        """会话是否还活着（读线程未因 EOF / 异常退出）。"""
        with self._lock:
            return self._alive

    @property
    def pid(self) -> int:
        """子进程 pid；拿不到时返回 0。"""
        try:
            return int(getattr(self._proc, "pid", 0) or 0)
        except Exception:
            return 0

    @property
    def exit_code(self) -> Optional[int]:
        """进程退出码；进程还在跑或底层不支持时返回 None。"""
        try:
            return int(self._proc.exitstatus)
        except Exception:
            return None

    def interrupt(self) -> None:
        """发一个 Ctrl-C，礼貌地请前台进程退出（取消任务时先走这一步）。"""
        try:
            self._proc.sendintr()
        except Exception:
            self.write("\x03")

    def write(self, data: str) -> None:
        if not data:
            return
        try:
            self._proc.write(data)
        except Exception:
            pass

    def resize(self, cols: int, rows: int) -> None:
        self._cols, self._rows = cols, rows
        try:
            self._proc.setwinsize(rows, cols)
        except Exception:
            pass

    def close(self) -> None:
        try:
            self._proc.close(force=True)
        except Exception:
            pass
        with self._lock:
            self._alive = False


def spawn(argv: Sequence[str], cwd, cols: int = 120, rows: int = 30) -> TermSession:
    """在一个伪终端里启动 argv，工作目录为 cwd，返回会话对象。"""
    if not available():
        raise TerminalError("当前环境不支持内嵌终端（需要 Windows 10+ 且安装了 pywinpty）")
    try:
        proc = winpty.PtyProcess.spawn(
            list(argv),
            cwd=str(cwd),
            dimensions=(rows, cols),
            backend=winpty.Backend.ConPTY,
        )
    except Exception as exc:
        raise TerminalError(f"终端启动失败：{exc}")
    return TermSession(proc, cols=cols, rows=rows)