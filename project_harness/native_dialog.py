#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 的“选择文件夹”对话框：直接调用系统的 IFileOpenDialog（FOS_PICKFOLDERS），只用 ctypes。

不用 pywebview 自带的文件夹对话框：它靠反射调用 .NET 的内部方法，在 pythonnet 3.1 下对话框一关闭
就抛异常，选中的路径也会丢失。这里在新开的 STA 线程里显示对话框（COM 要求的线程模型，
也不占用 pywebview 调用 js_api 的工作线程），所有者设为主窗口，所以它是主窗口的模态对话框。

非 Windows 平台不导入本模块，由 app.py 回退到 pywebview 自己的对话框。
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import POINTER, byref, c_ubyte, c_uint16, c_uint32, c_void_p, c_long, wintypes
from pathlib import Path
from typing import Optional

HRESULT = c_long
S_OK = 0
ERROR_CANCELLED = 1223  # 关闭对话框时 Show() 返回的 WIN32 错误码
_HRESULT_CANCELLED = 0x80070000 | ERROR_CANCELLED
_CLSCTX_INPROC_SERVER = 1
_COINIT_APARTMENTTHREADED = 2

_FOS_PICKFOLDERS = 0x20
_FOS_FORCEFILESYSTEM = 0x40
_FOS_PATHMUSTEXIST = 0x800
_SIGDN_FILESYSPATH = 0x80058000


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_uint32),
        ("Data2", c_uint16),
        ("Data3", c_uint16),
        ("Data4", c_ubyte * 8),
    ]


def _guid(text: str) -> GUID:
    """"{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}" → GUID。

    前三段是整数（结构体内部由 ctypes 按小端序存放），后两段共 8 个字节原样存放；
    整体内存布局与 uuid.UUID(text).bytes_le 一致。
    """
    first, second, third, fourth, fifth = text.strip("{}").split("-")
    return GUID(
        int(first, 16), int(second, 16), int(third, 16), (c_ubyte * 8)(*bytes.fromhex(fourth + fifth))
    )


_CLSID_FILE_OPEN_DIALOG = _guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
_IID_IFILE_OPEN_DIALOG = _guid("D57C7288-D4AD-4768-BE02-9D969532D960")
_IID_ISHELL_ITEM = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")

_ole32 = ctypes.OleDLL("ole32")  # OleDLL 会在 HRESULT 失败时自动抛 OSError
_ole32.CoInitializeEx.argtypes = [c_void_p, c_uint32]
_ole32.CoCreateInstance.argtypes = [
    POINTER(GUID), c_void_p, c_uint32, POINTER(GUID), POINTER(c_void_p)
]
_ole32.CoTaskMemFree.argtypes = [c_void_p]
_shell32 = ctypes.WinDLL("shell32")
_shell32.SHCreateItemFromParsingName.argtypes = [
    wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(c_void_p)
]
_shell32.SHCreateItemFromParsingName.restype = HRESULT


def _call(this: c_void_p, slot: int, *argument_types):
    """取出 COM 接口虚函数表里第 slot 个方法（前 3 个是 IUnknown 的）。

    返回的函数第一个参数是接口指针本身，调用时把 this 再传一次。
    """
    vtable = ctypes.cast(this, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(HRESULT, c_void_p, *argument_types)(vtable[slot])


def _check(result: int, what: str) -> None:
    if result != S_OK:
        raise OSError(f"{what} 失败（HRESULT 0x{result & 0xFFFFFFFF:08X}）")


def _release(this: c_void_p) -> None:
    _call(this, 2)(this)


def _choose(owner: int, initial: str, title: str) -> Optional[str]:
    """在已经初始化为 STA 的线程里显示对话框。"""
    dialog = c_void_p()
    _ole32.CoCreateInstance(
        byref(_CLSID_FILE_OPEN_DIALOG), None, _CLSCTX_INPROC_SERVER,
        byref(_IID_IFILE_OPEN_DIALOG), byref(dialog),
    )
    try:
        options = c_uint32()
        _check(_call(dialog, 10, POINTER(c_uint32))(dialog, byref(options)), "GetOptions")
        flags = _FOS_PICKFOLDERS | _FOS_FORCEFILESYSTEM | _FOS_PATHMUSTEXIST
        _check(_call(dialog, 9, c_uint32)(dialog, options.value | flags), "SetOptions")
        _call(dialog, 17, wintypes.LPCWSTR)(dialog, title)
        if initial and Path(initial).is_dir():
            item = c_void_p()
            created = _shell32.SHCreateItemFromParsingName(
                str(Path(initial)), None, byref(_IID_ISHELL_ITEM), byref(item)
            )
            if created == S_OK:
                _call(dialog, 12, c_void_p)(dialog, item)  # SetFolder：从上次的位置开始浏览
                _release(item)

        shown = _call(dialog, 3, c_void_p)(dialog, owner or None)  # IModalWindow::Show
        if shown != S_OK:
            if shown & 0xFFFFFFFF == _HRESULT_CANCELLED:
                return None  # 用户取消
            _check(shown, "Show")

        item = c_void_p()
        _check(_call(dialog, 20, POINTER(c_void_p))(dialog, byref(item)), "GetResult")
        try:
            name = c_void_p()
            get_name = _call(item, 5, c_uint32, POINTER(c_void_p))  # IShellItem::GetDisplayName
            _check(get_name(item, _SIGDN_FILESYSPATH, byref(name)), "GetDisplayName")
            try:
                return ctypes.wstring_at(name)
            finally:
                _ole32.CoTaskMemFree(name)
        finally:
            _release(item)
    finally:
        _release(dialog)


def pick_folder(owner: int = 0, initial: str = "", title: str = "选择文件夹") -> Optional[str]:
    """弹出系统的“选择文件夹”对话框，阻塞到用户关闭为止。

    owner 是主窗口的句柄（对话框是它的模态对话框），0 表示没有所有者。
    返回选中的目录；用户取消时返回 None。
    """
    outcome = {}

    def run():
        try:
            _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
            try:
                outcome["path"] = _choose(owner, initial, title)
            finally:
                _ole32.CoUninitialize()
        except OSError as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run, name="folder-dialog")
    worker.start()
    worker.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("path")
