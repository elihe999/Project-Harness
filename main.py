#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-harness 启动入口。

运行：python main.py [--db 数据库路径] [--serve [--port 端口]] [--debug]

双击 start.bat 时窗口模式交给 pythonw.exe 启动，所以没有控制台：pythonw 下 sys.stdout / sys.stderr
都是 None，print 和异常 traceback 都会被静默丢掉。进入 cli.main 之前先把它们接到应用数据目录下的
launcher.log（追加写），窗口没起来时还能从日志里看出原因。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from project_harness.cli import app_data_dir, main

LOG_NAME = "launcher.log"


def startup_log_path() -> Path:
    """启动日志的位置：应用数据目录下的 launcher.log。"""
    return app_data_dir() / LOG_NAME


def attach_startup_log() -> None:
    """没有控制台时，把 stdout / stderr 接到启动日志。

    控制台里跑（python main.py）什么都不做。日志文件打不开就算了——不能因为日志起不来就不开窗口。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        path = startup_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    stream.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} 启动 =====\n")
    stream.flush()
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


if __name__ == "__main__":
    attach_startup_log()
    raise SystemExit(main())
