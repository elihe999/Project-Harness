#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WSGI 应用：给前端提供静态文件，并把 POST /api/<方法名> 转发给 bridge.Api。

同一个应用在两种模式下复用：
- 窗口模式：交给 pywebview 的内置服务承载，页面通过 window.pywebview.api 调用 Python；
- 浏览器模式（--serve）：由 serve() 用 wsgiref 起一个本地服务，页面改走 /api。

由于是监听在 127.0.0.1 上的本地 HTTP 服务，/api 有三道防线，防止别的网页借用户的浏览器调用：
- 校验 Host 头必须是本机回环地址（挡 DNS 重绑定）；
- 只接受 Content-Type: application/json 的请求（跨站的“简单请求”带不上这个类型）；
- 要求带上每次启动随机生成的令牌，令牌只注入到同源的 index.html 里。
"""
from __future__ import annotations

import html
import inspect
import json
import secrets
import socketserver
import sys
import threading
import traceback
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs
from wsgiref import simple_server

from .bridge import Api

# 一次 Range 最多读这么一段；大视频由浏览器继续要后面的段，不会一次性进内存
MEDIA_RANGE_BYTES = 8 * 1024 * 1024
MEDIA_STREAM_CHUNK = 1024 * 1024

WEB_DIR = Path(__file__).resolve().parent / "web"
TOKEN_PLACEHOLDER = 'name="harness-token" content=""'
THEME_PLACEHOLDER = 'data-theme="__theme__"'
DENSITY_PLACEHOLDER = 'data-density="__density__"'
APP_NAME_PLACEHOLDER = "__app_name__"
DEFAULT_APP_NAME = "project-harness"
_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".woff2": "font/woff2",
    ".wav": "audio/wav",
}
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
# 页面不需要任何外部资源，也不执行内联脚本；media-src 'self' 是为自动化任务的语音播报提示音
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


class WebApp:
    """标准的 WSGI 可调用对象。"""

    def __init__(self, api: Api, static_dir: Path = WEB_DIR, token: Optional[str] = None):
        self._api = api
        self._static_dir = Path(static_dir)
        self._token = token or secrets.token_urlsafe(24)

    @property
    def token(self) -> str:
        return self._token

    def __call__(self, environ, start_response) -> list:
        method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "")
        if not self._is_loopback(environ.get("HTTP_HOST", "")):
            return self._send(start_response, "403 Forbidden", "只允许通过本机地址访问。")
        if method == "POST" and path.startswith("/api/"):
            return self._call_api(environ, start_response, path[len("/api/"):])
        if method == "GET":
            if path.startswith("/media/"):
                return self._media(environ, start_response, path[len("/media/"):])
            return self._static(start_response, path)
        return self._send(start_response, "405 Method Not Allowed", "不支持的请求方法。")

    # ── /api ────────────────────────────────────────────────

    def _call_api(self, environ, start_response, name: str) -> list:
        content_type = environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            return self._json(start_response, "415 Unsupported Media Type",
                              {"ok": False, "error": "接口只接受 JSON 请求。"})
        if environ.get("HTTP_HARNESS_TOKEN") != self._token:
            return self._json(start_response, "403 Forbidden",
                              {"ok": False, "error": "令牌无效。"})
        method = getattr(self._api, name, None) if name.isidentifier() else None
        if method is None or name.startswith("_") or not inspect.ismethod(method):
            return self._json(start_response, "404 Not Found",
                              {"ok": False, "error": f"没有这个接口：{name}"})
        try:
            args = json.loads(environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0)))
            if not isinstance(args, list):
                raise ValueError("请求体必须是参数数组")
        except (TypeError, ValueError) as exc:
            return self._json(start_response, "400 Bad Request",
                              {"ok": False, "error": f"请求参数有误：{exc}"})
        try:
            result = method(*args)
        except (TypeError, ValueError) as exc:
            return self._json(start_response, "400 Bad Request",
                              {"ok": False, "error": f"请求参数有误：{exc}"})
        except Exception as exc:
            # 不能让 wsgiref 吐出纯文本的 500 错误页：前端统一按 JSON 解析，
            # 一旦拿到 "A server error occurred..." 就会报 JSON 解析失败，用户看不到真实原因。
            traceback.print_exc(file=sys.stderr)
            return self._json(start_response, "500 Internal Server Error",
                              {"ok": False, "error": f"服务器内部错误：{exc}", "kind": "server_error"})
        return self._json(start_response, "200 OK", result)

    # ── 缩略图与音视频（画布节点上的预览）──────────────────

    def _media(self, environ, start_response, file_id: str):
        """GET /media/<资料 id>?t=<令牌>：画布上图片节点的缩略图、音频 / 视频的播放源。

        <img> / <audio> / <video> 带不了请求头，令牌只能走查询串；同源 + 回环 Host 校验 +
        Referrer-Policy: no-referrer 一起挡住别的网页拿它当探测手段。file_id 只能是库里
        登记过的资料，不接受路径，所以项目以外的文件也读不到。
        """
        query = parse_qs(environ.get("QUERY_STRING", ""))
        if (query.get("t") or [""])[0] != self._token:
            return self._send(start_response, "403 Forbidden", "令牌无效。")
        try:
            path, mime = self._api._media_file(file_id)
            size = path.stat().st_size
        except (LookupError, OSError):
            return self._send(start_response, "404 Not Found", "找不到这份媒体文件。")
        # 唯一允许缓存的一类响应：每次重画画布都不该重读一遍原文件
        cache = "private, max-age=300"
        accept = (("Accept-Ranges", "bytes"),)
        spec = (environ.get("HTTP_RANGE") or "").strip()
        if spec.startswith("bytes="):
            # 浏览器取音视频、拖动进度都会发 Range；只认单段，多段就当整份发
            start, end = self._parse_range(spec[len("bytes="):], size)
            if start is None:
                return self._send(start_response, "416 Range Not Satisfiable", "取不到这一段。", mime,
                                  (("Content-Range", "bytes */%d" % size),), cache=cache)
            end = min(end, start + MEDIA_RANGE_BYTES - 1)
            try:
                with path.open("rb") as handle:
                    handle.seek(start)
                    data = handle.read(end - start + 1)
            except OSError:
                return self._send(start_response, "404 Not Found", "找不到这份媒体文件。")
            return self._send(
                start_response, "206 Partial Content", data, mime,
                accept + (("Content-Range", "bytes %d-%d/%d" % (start, start + len(data) - 1, size)),),
                cache=cache,
            )
        try:
            handle = path.open("rb")
        except OSError:
            return self._send(start_response, "404 Not Found", "找不到这份媒体文件。")
        start_response("200 OK", self._response_headers(mime, size, cache, accept))
        return self._read_chunks(handle)

    @staticmethod
    def _read_chunks(handle):
        """WSGI 的流式响应体；生成器的 close() 会把文件句柄一起收掉。"""
        try:
            while True:
                chunk = handle.read(MEDIA_STREAM_CHUNK)
                if not chunk:
                    break
                yield chunk
        finally:
            handle.close()

    @staticmethod
    def _parse_range(spec: str, size: int) -> tuple:
        """解析 `bytes=start-end` 的单段 range；看不懂或越界返回 (None, None)。"""
        first, _, last = spec.split(",")[0].strip().partition("-")
        try:
            if not first:
                start, end = max(size - int(last), 0), size - 1
            else:
                start = int(first)
                end = int(last) if last else size - 1
        except ValueError:
            return None, None
        if size <= 0 or start >= size or start > end:
            return None, None
        return start, min(end, size - 1)

    # ── 静态文件 ────────────────────────────────────────────

    def _static(self, start_response, path: str) -> list:
        target = self._static_dir / ("index.html" if path in ("", "/") else path.lstrip("/"))
        try:
            resolved = target.resolve()
            resolved.relative_to(self._static_dir.resolve())  # 允许子目录（如 vendor/），但必须仍在 web/ 内
            inside = resolved.is_file()
            target = resolved
        except (OSError, ValueError):
            inside = False
        if not inside:
            return self._send(start_response, "404 Not Found", "找不到这个文件。")
        body = target.read_bytes()
        if target.suffix == ".html":
            body = self._render(body)
        return self._send(start_response, "200 OK", body,
                          _MIME.get(target.suffix, "application/octet-stream"))

    def _render(self, body: bytes) -> bytes:
        """把每次启动的令牌和用户选过的主题、列表密度、应用名称填进 index.html。

        主题必须赶在首次绘制之前定下来，否则会先闪一下另一种配色；设置存在数据库里，
        页面脚本要到绘制之后才读得到，所以只能在这里随页面一起发给浏览器。
        没选过主题时留空，由 theme.js 跟随系统；没选过密度时也是空值，即“舒适”；
        应用名称没设过就用内置的 project-harness。
        """
        settings = self._api.get_settings().get("settings", {})
        saved = settings.get("theme", "")
        theme = saved if saved in ("light", "dark") else ""  # 这是要拼进标记里的值，只放过已知的取值
        saved = settings.get("density", "")
        density = saved if saved == "compact" else ""  # 同上：白名单之外一律当默认值
        # 应用名称同样要赶在首次绘制前定下来（标题、窗口标题）；即使有人绕过程序改了库里
        # 的值，也先转义再拼进文本节点，标记注入无从谈起
        app_name = html.escape((settings.get("app_name") or "").strip() or DEFAULT_APP_NAME)
        return body.replace(
            TOKEN_PLACEHOLDER.encode("utf-8"),
            f'name="harness-token" content="{self._token}"'.encode("utf-8"),
        ).replace(  # 令牌只出现在同源的页面里，别的网站读不到
            DENSITY_PLACEHOLDER.encode("utf-8"),
            f'data-density="{density}"'.encode("utf-8"),
        ).replace(
            THEME_PLACEHOLDER.encode("utf-8"),
            f'data-theme="{theme}"'.encode("utf-8"),
        ).replace(
            APP_NAME_PLACEHOLDER.encode("utf-8"),
            app_name.encode("utf-8"),
        )

    # ── 工具 ────────────────────────────────────────────────

    @staticmethod
    def _is_loopback(host_header: str) -> bool:
        """Host 头形如 127.0.0.1:8765；[::1]:8765 的主机名要连同方括号比较。"""
        host = host_header.rsplit(":", 1)[0] if ":" in host_header else host_header
        return host in _LOOPBACK_HOSTS

    def _json(self, start_response, status: str, payload: dict) -> list:
        return self._send(start_response, status,
                          json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          "application/json; charset=utf-8")

    @staticmethod
    def _response_headers(content_type: str, length: int, cache: str, headers: tuple = ()) -> list:
        return [
            ("Content-Type", content_type),
            ("Content-Length", str(length)),
            ("Cache-Control", cache),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", _CSP),
            *headers,
        ]

    @staticmethod
    def _send(start_response, status: str, body, content_type: str = "text/plain; charset=utf-8",
              headers: tuple = (), cache: str = "no-store") -> list:
        data = body if isinstance(body, bytes) else str(body).encode("utf-8")
        start_response(status, WebApp._response_headers(content_type, len(data), cache, headers))
        return [data]


class _ThreadingWSGIServer(socketserver.ThreadingMixIn, simple_server.WSGIServer):
    daemon_threads = True


class _QuietHandler(simple_server.WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - 父类签名的参数名
        pass


def serve(api: Api, port: int = 8765, open_browser: bool = True) -> int:
    """浏览器模式：在 127.0.0.1 上提供服务并打开默认浏览器。Ctrl+C 结束。"""
    server = simple_server.make_server(
        "127.0.0.1", port, WebApp(api), server_class=_ThreadingWSGIServer,
        handler_class=_QuietHandler,
    )
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"project-harness 已启动：{url}\n按 Ctrl+C 结束。", flush=True)
    if open_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover - 手动调试用：python -m project_harness.webapp
    from .cli import build_parser
    from .storage import Store

    arguments = build_parser().parse_args()
    sys.exit(serve(Api(Store(arguments.db or ":memory:"), mode="browser"), arguments.port))
