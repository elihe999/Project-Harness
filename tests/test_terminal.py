#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内嵌终端（ConPTY）的最小集成测试：起一个伪终端、读输出、再关掉。"""
import os
import sys
import time
import unittest

from project_harness import terminal


@unittest.skipUnless(terminal.available(), "需要 Windows + pywinpty")
class TermSessionTestCase(unittest.TestCase):
    def _drain_until(self, session, needle, timeout=8):
        text = ""
        deadline = time.time() + timeout
        while time.time() < deadline:
            data, _alive = session.drain()
            text += data
            if needle in text:
                break
            time.sleep(0.05)
        return text

    def test_spawn_read_and_close(self):
        session = terminal.spawn([sys.executable, "-c", 'print("HELLO_PTY")'], os.getcwd())
        self.addCleanup(session.close)
        self.assertIn("HELLO_PTY", self._drain_until(session, "HELLO_PTY"))

    def test_resize_does_not_raise(self):
        session = terminal.spawn([sys.executable, "-c", "import time; time.sleep(0.4)"], os.getcwd())
        self.addCleanup(session.close)
        session.resize(100, 40)  # 不应抛异常


if __name__ == "__main__":
    unittest.main()