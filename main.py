#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-harness 启动入口。

运行：python main.py [--db 数据库路径] [--serve [--port 端口]] [--debug]
"""
from project_harness.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
