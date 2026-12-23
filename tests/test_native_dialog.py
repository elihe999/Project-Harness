#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""native_dialog（自己实现的 Windows“选择文件夹”对话框）的单元测试。

真实的弹出、选目录、取消由 tests/test_gui.py 在子进程里验证；这里只测不需要桌子的部分。
"""
import sys
import unittest
import uuid

if sys.platform == "win32":
    from project_harness import native_dialog
else:  # pragma: no cover - 非 Windows 平台不导入这个模块
    native_dialog = None


@unittest.skipUnless(sys.platform == "win32", "native_dialog 只在 Windows 上可用")
class GuidTestCase(unittest.TestCase):
    def test_layout_matches_the_windows_guid_layout(self):
        # COM 靠这 16 个字节认接口：前三段是小端序的整数，后 8 个字节原样
        for text in (
            "DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7",
            "D57C7288-D4AD-4768-BE02-9D969532D960",
            "{43826D1E-E718-42EE-BC55-A1E261C37BFE}",
        ):
            with self.subTest(guid=text):
                self.assertEqual(bytes(native_dialog._guid(text)), uuid.UUID(text).bytes_le)

    def test_constants_are_the_documented_shell_ids(self):
        self.assertEqual(str(uuid.UUID(bytes_le=bytes(native_dialog._CLSID_FILE_OPEN_DIALOG))).upper(),
                         "DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
        self.assertEqual(str(uuid.UUID(bytes_le=bytes(native_dialog._IID_IFILE_OPEN_DIALOG))).upper(),
                         "D57C7288-D4AD-4768-BE02-9D969532D960")
        self.assertEqual(str(uuid.UUID(bytes_le=bytes(native_dialog._IID_ISHELL_ITEM))).upper(),
                         "43826D1E-E718-42EE-BC55-A1E261C37BFE")


if __name__ == "__main__":
    unittest.main()
