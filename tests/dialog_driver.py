#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在测试里驱动真实的 Windows 系统对话框（“选择文件夹”“另存为”），只用 Win32 消息。

不依赖按钮文字（系统语言不同，文字也不同）：取消发 WM_COMMAND + IDCANCEL，确认发 WM_COMMAND + IDOK；
“文件夹 / 文件名”输入框是对话框里的 Edit 控件。仅在 Windows 上由 tests/gui_runner.py 使用。
"""
import ctypes
import time
from ctypes import wintypes
from typing import Callable, List, Optional, Tuple

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPWSTR,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
user32.SendMessageTimeoutW.restype = wintypes.LPARAM
CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [CALLBACK, wintypes.LPARAM]
user32.EnumChildWindows.argtypes = [wintypes.HWND, CALLBACK, wintypes.LPARAM]
user32.GetDlgCtrlID.argtypes = [wintypes.HWND]
user32.GetDlgCtrlID.restype = ctypes.c_int

WM_COMMAND, WM_SETTEXT = 0x0111, 0x000C
IDOK, IDCANCEL = 1, 2
GW_OWNER = 4
SETTLE = 1.0  # 对话框刚出现时还没初始化完，这时发的消息会被丢掉


def class_name(hwnd: int) -> str:
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, name, 256)
    return name.value


def text_of(hwnd: int) -> str:
    title = ctypes.create_unicode_buffer(2048)
    user32.GetWindowTextW(hwnd, title, 2048)
    return title.value


def wait_until(predicate: Callable[[], bool], timeout: float, what: str) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def system_dialog(timeout: float = 20) -> Optional[int]:
    """等待本进程弹出系统对话框（类名 #32770）并完成初始化，返回它的句柄；超时返回 None。"""
    found = []

    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == kernel32.GetCurrentProcessId() and class_name(hwnd) == "#32770":
            found.append(hwnd)
        return True

    def ready():
        found.clear()
        user32.EnumWindows(CALLBACK(visit), 0)
        return any(user32.IsWindowVisible(hwnd) for hwnd in found)

    if not wait_until(ready, timeout, "系统对话框"):
        return None
    time.sleep(SETTLE)
    return found[0]


def children(hwnd: int) -> List[Tuple[int, str, str]]:
    result = []

    def visit(child, _lparam):
        result.append((child, class_name(child), text_of(child)))
        return True

    user32.EnumChildWindows(hwnd, CALLBACK(visit), 0)
    return result


def edit_boxes(hwnd: int) -> List[int]:
    return [child for child, name, _ in children(hwnd) if name == "Edit"]


def file_name_edit(hwnd: int) -> Optional[int]:
    """“打开文件”对话框的文件名输入框：优先按标准控件 ID 1148 (0x47C) 找。"""
    edits = edit_boxes(hwnd)
    for child in edits:
        if user32.GetDlgCtrlID(child) == 1148:
            return child
    return edits[0] if edits else None


def confirm_files(hwnd: int, paths) -> bool:
    """在“打开文件”对话框里填入一个或多个完整路径（多选要逐个用引号包起来）并确认。"""
    edit = file_name_edit(hwnd)
    if edit is None:
        return False
    text = " ".join(f'"{path}"' for path in paths)
    return confirm(hwnd, text, edit)


def set_text(hwnd: int, text: str) -> None:
    user32.SendMessageTimeoutW(hwnd, WM_SETTEXT, 0, str(text), 2, 3000, None)


def command(hwnd: int, identifier: int) -> None:
    user32.PostMessageW(hwnd, WM_COMMAND, identifier, 0)


def owner_of(hwnd: int) -> int:
    return user32.GetWindow(hwnd, GW_OWNER)


def gone(hwnd: int) -> bool:
    return not user32.IsWindow(hwnd)


def cancel(hwnd: int) -> bool:
    """点“取消”，等对话框关闭。"""
    command(hwnd, IDCANCEL)
    return wait_until(lambda: gone(hwnd), 5, "对话框取消后关闭")


def confirm(hwnd: int, path, edit: Optional[int] = None) -> bool:
    """在输入框里填入完整路径并确认，等对话框关闭。

    edit 是输入框的句柄，省略时取对话框里的第一个 Edit 控件（“选择文件夹”对话框的文件夹输入框）。
    “选择文件夹”对话框里，填的路径如果是个目录，第一次确认只是进入这个目录，所以要再确认一次；
    确认没有生效时会重发（对话框偶尔还没准备好）。
    """
    set_text(edit if edit is not None else edit_boxes(hwnd)[0], path)
    for _ in range(5):
        command(hwnd, IDOK)
        if wait_until(lambda: gone(hwnd), 3, "对话框确认后关闭"):
            return True
        time.sleep(0.5)
    return False
