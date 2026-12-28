#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行入口：python main.py [--db 路径] [--serve [--port 端口]]"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

from . import __version__
from .storage import Store

APP_DIR_NAME = "project-harness"


def app_data_dir() -> Path:
    """应用数据目录：Windows 下为 %APPDATA%\\project-harness，其他系统为 ~/.project-harness。"""
    appdata = os.environ.get("APPDATA")
    return Path(appdata) / APP_DIR_NAME if appdata else Path.home() / f".{APP_DIR_NAME}"


def default_db_path() -> Path:
    """默认数据库位置，可用环境变量 PROJECT_HARNESS_DB 覆盖。

    Windows 下为 %APPDATA%\\project-harness\\projects.db，
    其他系统为 ~/.project-harness/projects.db。
    """
    override = os.environ.get("PROJECT_HARNESS_DB")
    if override:
        return Path(override).expanduser()
    return app_data_dir() / "projects.db"


def webview_data_dir(store: Store) -> Path:
    """窗口模式下 WebView2 引擎的临时用户数据目录（只在运行期间存在，关闭窗口后 pywebview 会删除）。

    里面不含应用数据。放在数据库旁边，用 --db 指向别处时各用各的；内存库没有“旁边”，用临时目录。
    """
    if store.db_path.name == ":memory:":
        return Path(tempfile.gettempdir()) / APP_DIR_NAME / "webview"
    return store.db_path.parent / "webview"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="project-harness",
        description="面向 vibecoding 的项目管理工具：创建项目并管理其需求。",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        help=f"数据库文件路径（默认：{default_db_path()}；也可用环境变量 PROJECT_HARNESS_DB 指定）",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="不用桌面窗口，改为启动本地服务并在默认浏览器里打开（不需要 pywebview）",
    )
    parser.add_argument(
        "--port", type=int, default=8765, metavar="PORT", help="--serve 使用的端口，默认 8765"
    )
    parser.add_argument("--debug", action="store_true", help="打开窗口的开发者工具")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        store = Store(args.db or default_db_path())
    except (OSError, sqlite3.Error) as exc:
        print(f"无法打开数据库：{exc}", file=sys.stderr)
        return 1

    if args.serve:
        from .bridge import Api
        from .webapp import serve

        api = Api(store, mode="browser")
        try:
            return serve(api, port=args.port)
        finally:
            api._shutdown_automation()  # 停止调度分发；遗留 running 由下次启动修复
            store.close()

    # 界面模块延迟导入：--help、--version 和 --serve 都不依赖 pywebview。
    # pywebview 是在 run_window 里才导入的，所以调用本身也要包在 try 里。
    try:
        from .app import run_window
        return run_window(store, data_dir=webview_data_dir(store), debug=args.debug)
    except ImportError as exc:
        store.close()
        print(
            f"当前 Python 没有安装 pywebview，无法打开桌面窗口（{exc}）。\n"
            "  安装：pip install -r requirements.txt\n"
            "  或者改用浏览器打开：python main.py --serve",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
