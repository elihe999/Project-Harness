#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""窗口模式：用 pywebview 把前端（project_harness/web）装进原生窗口。

高分屏缩放由 pywebview 自己处理（Windows 后端会声明 DPI 感知并按逻辑像素定窗口尺寸），
这里不需要再做任何 DPI 设置。
"""
from __future__ import annotations

import sys
from pathlib import Path

from .bridge import Api
from .storage import Store
from .webapp import WebApp

WINDOW_TITLE = "project-harness"
WINDOW_SIZE = (1180, 760)
MIN_SIZE = (900, 560)
# 窗口出现时先铺这个底色，避免闪一下白屏；与前端浅色主题的页面底色一致
BACKGROUND_COLOR = "#F7F8F8"
MARKDOWN_FILTER = ("Markdown 文档 (*.md)",)
XMIND_FILTER = ("XMind 文件 (*.xmind)",)
LOCALIZATION = {
    "global.ok": "确定",
    "global.cancel": "取消",
    "global.saveFile": "保存文件",
    "global.quit": "退出",
    "global.quitConfirmation": "确定要退出吗？",
    "windows.fileFilter.allFiles": "所有文件",
    "windows.fileFilter.otherFiles": "其他文件类型",
}


def window_handle(window) -> int:
    """主窗口的原生句柄。pywebview 要等窗口创建好之后才设置 native，所以拿不到时返回 0。

    WinForms 后端给的是 .NET 的 IntPtr（pythonnet 3 不能直接 int()），要用它的 ToInt64()。
    """
    handle = getattr(getattr(window, "native", None), "Handle", None)
    if handle is None:
        return 0
    to_int = getattr(handle, "ToInt64", None)
    return int(to_int() if to_int else handle)


class WindowDialogs:
    """把系统的文件对话框包成 bridge.Api 需要的两个函数。"""

    def __init__(self, window) -> None:
        import webview

        self._FileDialog = webview.FileDialog
        self._window = window

    def pick_folder(self, initial: str = "", title: str = "选择项目目录"):
        """返回选中的目录；用户取消时返回 None。"""
        if sys.platform == "win32":
            # pywebview 自带的文件夹对话框在 pythonnet 3.1 下不可用，Windows 上用自己的实现
            from .native_dialog import pick_folder

            return pick_folder(owner=window_handle(self._window), initial=initial, title=title)
        chosen = self._window.create_file_dialog(
            self._FileDialog.FOLDER, directory=initial or ""
        )
        return chosen[0] if chosen else None

    def pick_files(self, initial: str = ""):
        """弹出多选文件对话框，返回路径列表；用户取消时返回空列表。

        Windows 下 pywebview 的 OPEN 用的是标准 WinForms.OpenFileDialog，不经过
        OpenFolderDialog 那套反射，可以直接用。
        """
        chosen = self._window.create_file_dialog(
            self._FileDialog.OPEN, directory=initial or "", allow_multiple=True
        )
        return list(chosen or ())

    def save_text(self, filename: str, content: str):
        """弹出“另存为”并写入文件；用户取消时返回 None。"""
        chosen = self._window.create_file_dialog(
            self._FileDialog.SAVE, save_filename=filename, file_types=MARKDOWN_FILTER
        )
        if not chosen:
            return None
        path = Path(chosen[0])
        path.write_text(content, encoding="utf-8")
        return str(path)

    def save_bytes(self, filename: str, data: bytes, file_types=XMIND_FILTER):
        """弹出“另存为”并写入二进制；用户取消时返回 None。"""
        chosen = self._window.create_file_dialog(
            self._FileDialog.SAVE, save_filename=filename, file_types=file_types
        )
        if not chosen:
            return None
        path = Path(chosen[0])
        path.write_bytes(data)
        return str(path)


def run_window(store: Store, data_dir: Path, debug: bool = False) -> int:
    """打开主窗口，阻塞到用户关闭为止。pywebview 要求在主线程调用。"""
    import webview

    api = Api(store, mode="window")
    window = webview.create_window(
        WINDOW_TITLE,
        url=WebApp(api),
        js_api=api,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=MIN_SIZE,
        background_color=BACKGROUND_COLOR,
        text_select=True,
    )
    api._attach_dialogs(WindowDialogs(window))
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        webview.start(
            # 隐私模式（pywebview 的默认值）：WebView2 的用户数据目录只在运行期间存在，关掉窗口后由
            # pywebview 删除。应用的全部数据——项目、需求、界面偏好——都在 SQLite 里，前端不往浏览器的
            # 存储里写任何东西，所以没有需要跨启动保留的浏览器数据，不要改成 private_mode=False
            storage_path=str(data_dir),
            localization=LOCALIZATION,
            debug=debug,
        )
    finally:
        api._shutdown_automation()  # 停止调度分发；进行中的执行由启动恢复兜底
        store.close()
    return 0
