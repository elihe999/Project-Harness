#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""webapp 的单元测试：直接以 WSGI 方式调用应用，不起服务、不开窗口。"""
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from project_harness.bridge import Api
from project_harness.storage import Store
from project_harness.webapp import (
    APP_NAME_PLACEHOLDER,
    DENSITY_PLACEHOLDER,
    THEME_PLACEHOLDER,
    TOKEN_PLACEHOLDER,
    WEB_DIR,
    WebApp,
)


def call(app, method="GET", path="/", body=b"", **headers):
    environ = {}
    setup_testing_defaults(environ)
    query = ""
    if "?" in path:  # 真实服务器会把查询串从 PATH_INFO 里切出来放进 QUERY_STRING
        path, query = path.split("?", 1)
    environ.update({
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "wsgi.input": io.BytesIO(body),
        "CONTENT_LENGTH": str(len(body)),
    })
    for name, value in headers.items():
        # WSGI 里 Content-Type 是特殊字段，不放在 HTTP_ 前缀下
        key = "CONTENT_TYPE" if name.lower() == "content-type" else "HTTP_" + name.upper().replace("-", "_")
        environ[key] = value
    captured = {}

    def start_response(status, response_headers, exc_info=None):
        captured["status"] = status
        captured["headers"] = dict(response_headers)

    chunks = app(environ, start_response)
    return captured["status"], captured["headers"], b"".join(chunks)


class FakeStatic:
    """一个最小的静态目录，让测试不依赖真实前端文件。"""

    def __init__(self, root: Path):
        (root / "index.html").write_text(
            f'<html {THEME_PLACEHOLDER} {DENSITY_PLACEHOLDER}>'
            f"<head><meta {TOKEN_PLACEHOLDER}><title>{APP_NAME_PLACEHOLDER}</title></head>"
            f"<body>hi</body></html>",
            encoding="utf-8",
        )
        (root / "app.css").write_text("body{}", encoding="utf-8")
        (root / "app.js").write_text(";", encoding="utf-8")
        (root / "assets").mkdir()
        (root / "assets" / "vibe-terms.json").write_text("{}", encoding="utf-8")
        (root.parent / "neighbor.txt").write_text("secret", encoding="utf-8")


class WebAppTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.static = self.root / "web"
        self.static.mkdir()
        FakeStatic(self.static)
        self.store = Store(self.root / "db.sqlite")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="browser")
        self.app = WebApp(self.api, static_dir=self.static, token="t0ken")
        self.blog = self.store.create_project("博客系统")

    def json_call(self, method, args, **headers):
        body = json.dumps(args, ensure_ascii=False).encode("utf-8")
        return call(self.app, "POST", f"/api/{method}", body, **headers)

    # ── 静态文件 ────────────────────────────────────────────

    def test_index_is_served_with_the_token_injected(self):
        status, headers, body = call(self.app)
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn('name="harness-token" content="t0ken"', body.decode("utf-8"))
        self.assertNotIn('content=""', body.decode("utf-8"))

    def test_index_carries_the_saved_theme_before_the_first_paint(self):
        # 主题必须在页面第一次绘制前定下来，而设置在数据库里，所以随页面一起发给浏览器
        self.assertIn('data-theme=""', call(self.app)[2].decode("utf-8"))  # 没选过：跟随系统
        self.store.set_setting("theme", "dark")
        page = call(self.app)[2].decode("utf-8")
        self.assertIn('data-theme="dark"', page)
        self.assertNotIn("__theme__", page)

    def test_index_carries_the_saved_density_before_the_first_paint(self):
        # 密度同理：列表行高要在首次绘制前就对，不能先画一遍“舒适”再跳成“紧凑”
        self.assertIn('data-density=""', call(self.app)[2].decode("utf-8"))  # 没选过：舒适
        self.store.set_setting("density", "compact")
        page = call(self.app)[2].decode("utf-8")
        self.assertIn('data-density="compact"', page)
        self.assertNotIn("__density__", page)

    def test_the_saved_density_is_never_pasted_into_the_markup_verbatim(self):
        conn = sqlite3.connect(self.store.db_path)
        conn.execute("INSERT INTO settings (key, value) VALUES ('density', ?)", ('"><script>alert(1)</script>',))
        conn.commit()
        conn.close()
        page = call(self.app)[2].decode("utf-8")
        self.assertIn('data-density=""', page)
        self.assertNotIn("<script>alert", page)

    def test_the_saved_theme_is_never_pasted_into_the_markup_verbatim(self):
        # 即使有人绕过程序直接改了数据库，页面标记里也只可能出现已知的取值
        conn = sqlite3.connect(self.store.db_path)
        conn.execute("INSERT INTO settings (key, value) VALUES ('theme', ?)",
                     ('"><script>alert(1)</script>',))
        conn.commit()
        conn.close()
        page = call(self.app)[2].decode("utf-8")
        self.assertIn('data-theme=""', page)
        self.assertNotIn("<script>alert", page)

    def test_index_carries_the_saved_app_name_before_the_first_paint(self):
        # 名称同样赶在首次绘制前定下来，免得标题先闪一下默认的 project-harness
        self.assertIn("<title>project-harness</title>", call(self.app)[2].decode("utf-8"))
        self.store.set_setting("app_name", "我的工作台")
        page = call(self.app)[2].decode("utf-8")
        self.assertIn("<title>我的工作台</title>", page)
        self.assertNotIn(APP_NAME_PLACEHOLDER, page)

    def test_the_saved_app_name_is_escaped(self):
        # 直接改库塞进来的标记同样只按文本渲染
        conn = sqlite3.connect(self.store.db_path)
        conn.execute("INSERT INTO settings (key, value) VALUES ('app_name', ?)",
                     ('"><script>alert(1)</script>',))
        conn.commit()
        conn.close()
        page = call(self.app)[2].decode("utf-8")
        self.assertNotIn("<script>alert", page)
        self.assertNotIn('"><script', page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_assets_have_the_right_mime_types(self):
        for path, mime in (("/app.css", "text/css; charset=utf-8"),
                           ("/app.js", "text/javascript; charset=utf-8"),
                           ("/assets/vibe-terms.json", "application/json; charset=utf-8")):
            status, headers, _ = call(self.app, path=path)
            self.assertEqual((status, headers["Content-Type"]), ("200 OK", mime), path)

    def test_files_outside_the_web_directory_are_not_served(self):
        for path in ("/../neighbor.txt", "/..%2Fneighbor.txt", "/sub/../../neighbor.txt"):
            status, _, body = call(self.app, path=path)
            self.assertEqual(status, "404 Not Found", path)
            self.assertNotIn(b"secret", body)

    def test_security_headers(self):
        _, headers, _ = call(self.app)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_requests_from_other_hosts_are_rejected(self):
        # 挡 DNS 重绑定：Host 必须是回环地址
        self.assertEqual(call(self.app, Host="evil.example:8765")[0], "403 Forbidden")
        self.assertEqual(call(self.app, Host="localhost:8765")[0], "200 OK")
        self.assertEqual(call(self.app, Host="[::1]:8765")[0], "200 OK")

    def test_only_get_and_api_post_are_allowed(self):
        self.assertEqual(call(self.app, "DELETE", "/")[0], "405 Method Not Allowed")

    # ── /media（画布节点上的缩略图与音视频）────────────────

    def test_media_endpoint_serves_registered_media(self):
        png = self.root / "截图.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 24)
        mp3 = self.root / "录音.mp3"
        mp3.write_bytes(b"ID3" + b"0" * 24)
        movie = self.root / "演示.mp4"
        movie.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 24)
        note = self.root / "说明.md"
        note.write_text("x", encoding="utf-8")
        image = self.store.create_project_file(self.blog.id, str(png), "截图.png")
        audio = self.store.create_project_file(self.blog.id, str(mp3), "录音.mp3")
        video = self.store.create_project_file(self.blog.id, str(movie), "演示.mp4")
        text = self.store.create_project_file(self.blog.id, str(note), "说明.md")
        for file, mime in ((image, "image/png"), (audio, "audio/mpeg"), (video, "video/mp4")):
            status, headers, body = call(self.app, path=f"/media/{file.id}?t=t0ken")
            self.assertEqual((status, headers["Content-Type"]), ("200 OK", mime))
            self.assertEqual(body, Path(file.path).read_bytes())
            self.assertNotEqual(headers["Cache-Control"], "no-store")  # 重画画布时不该重读原文件
        # 浏览器取音频时会发 Range：回 206 和正确的那一段
        status, headers, body = call(
            self.app, path=f"/media/{audio.id}?t=t0ken", Range="bytes=4-9")
        self.assertEqual(status, "206 Partial Content")
        self.assertEqual(body, Path(audio.path).read_bytes()[4:10])
        self.assertEqual(headers["Content-Range"], "bytes 4-9/%d" % Path(audio.path).stat().st_size)
        status, headers, _ = call(self.app, path=f"/media/{audio.id}?t=t0ken")
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(
            call(self.app, path=f"/media/{audio.id}?t=t0ken", Range="bytes=999999-")[0],
            "416 Range Not Satisfiable",
        )
        # 没令牌、不是图片 / 音频 / 视频、id 不存在、想借路径读别的文件：都拿不到内容
        self.assertEqual(call(self.app, path=f"/media/{image.id}")[0], "403 Forbidden")
        self.assertEqual(call(self.app, path=f"/media/{text.id}?t=t0ken")[0], "404 Not Found")
        self.assertEqual(call(self.app, path="/media/nope?t=t0ken")[0], "404 Not Found")
        status, _, body = call(self.app, path="/media/..%2F..%2Fneighbor.txt?t=t0ken")
        self.assertEqual(status, "404 Not Found")
        self.assertNotIn(b"secret", body)

    # ── /api ────────────────────────────────────────────────

    def test_api_round_trip(self):
        status, headers, body = self.json_call("list_projects", [], **{"Harness-Token": "t0ken",
                                                                        "Content-Type": "application/json"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertEqual([p["name"] for p in payload["projects"]], ["博客系统"])

    def test_settings_api_round_trip(self):
        headers = {"Content-Type": "application/json", "Harness-Token": "t0ken"}
        status, _, body = self.json_call("save_setting", ["theme", "dark"], **headers)
        self.assertEqual(status, "200 OK")
        self.assertEqual(json.loads(body), {"ok": True, "settings": {"theme": "dark"}})
        status, _, body = self.json_call("get_settings", [], **headers)
        self.assertEqual((status, json.loads(body)["settings"]), ("200 OK", {"theme": "dark"}))
        # 写接口同样受令牌保护
        self.assertEqual(
            self.json_call("save_setting", ["theme", "light"], **{"Content-Type": "application/json"})[0],
            "403 Forbidden",
        )
        self.assertEqual(self.store.get_settings(), {"theme": "dark"})

    def test_api_requires_json_content_type(self):
        # 没有 JSON 内容类型的跨站“简单请求”到不了 Python
        status, _, body = self.json_call("delete_project", [self.blog.id],
                                         **{"Harness-Token": "t0ken"})
        self.assertEqual(status, "415 Unsupported Media Type")
        self.assertFalse(json.loads(body)["ok"])

    def test_api_requires_the_token(self):
        headers = {"Content-Type": "application/json"}
        self.assertEqual(self.json_call("delete_project", [self.blog.id], **headers)[0],
                         "403 Forbidden")
        self.assertEqual(
            self.json_call("delete_project", [self.blog.id], **headers, **{"Harness-Token": "wrong"})[0],
            "403 Forbidden",
        )
        self.assertEqual(len(self.store.list_projects()), 1)

    def test_api_refuses_unknown_or_private_methods(self):
        headers = {"Content-Type": "application/json", "Harness-Token": "t0ken"}
        for name in ("nope", "_pair", "save_project.x", "STORE"):
            status, _, body = call(self.app, "POST", f"/api/{name}", b"[]", **headers)
            self.assertEqual(status, "404 Not Found", name)
            self.assertFalse(json.loads(body)["ok"])

    def test_api_reports_bad_arguments_as_envelopes(self):
        headers = {"Content-Type": "application/json", "Harness-Token": "t0ken"}
        for body in (b"{}", b"not json", b"[1, 2, 3]"):
            status, _, payload = call(self.app, "POST", "/api/app_info", body, **headers)
            self.assertEqual(status, "400 Bad Request", body)
            self.assertFalse(json.loads(payload)["ok"])

    def test_expected_errors_are_json_not_tracebacks(self):
        status, _, body = self.json_call(
            "save_project", [{"name": "博客系统"}],
            **{"Content-Type": "application/json", "Harness-Token": "t0ken"},
        )
        self.assertEqual(status, "200 OK")
        self.assertEqual(json.loads(body)["kind"], "duplicate")

    def test_unexpected_api_exception_is_json_not_plain_text(self):
        # 未预期异常不能让 wsgiref 返回 "A server error occurred..."，否则前端 JSON.parse 会崩
        from unittest import mock

        def boom(self):
            raise RuntimeError("数据库突发异常")

        with mock.patch.object(Api, "app_info", boom), mock.patch("sys.stderr", io.StringIO()):
            status, headers, body = self.json_call(
                "app_info", [],
                **{"Content-Type": "application/json", "Harness-Token": "t0ken"},
            )
        self.assertEqual(status, "500 Internal Server Error")
        self.assertIn("application/json", headers["Content-Type"])
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["kind"], "server_error")
        self.assertIn("数据库突发异常", payload["error"])

    def test_token_is_random_by_default(self):
        self.assertNotEqual(WebApp(self.api, self.static).token, WebApp(self.api, self.static).token)


class ShippedFrontendTestCase(unittest.TestCase):
    """真实前端文件必须满足的契约（不需要浏览器就能检查的部分）。"""

    @classmethod
    def setUpClass(cls):
        cls.index = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    def test_index_declares_language_and_placeholders(self):
        self.assertIn('lang="zh-CN"', self.index)
        self.assertIn(TOKEN_PLACEHOLDER, self.index)
        self.assertIn(APP_NAME_PLACEHOLDER, self.index)
        # 主题由本地服务按数据库里的设置填进根元素；theme.js 排在样式表之前，只负责“跟随系统”
        self.assertIn(f'<html lang="zh-CN" {THEME_PLACEHOLDER} {DENSITY_PLACEHOLDER}>', self.index)
        self.assertLess(self.index.index('<script src="theme.js">'), self.index.index("app.css"))

    def test_the_page_never_uses_browser_storage(self):
        # 所有要落盘的东西都在 SQLite 里：前端不许用 localStorage / sessionStorage / cookie
        import re
        for name in ("index.html", "app.js", "theme.js"):
            source = (WEB_DIR / name).read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"localStorage|sessionStorage|document\.cookie", source), name
            )

    def test_referenced_local_assets_exist(self):
        for name in ("app.css", "app.js"):
            self.assertTrue((WEB_DIR / name).is_file(), name)
            self.assertIn(name, self.index)

    def test_api_client_does_not_parse_non_json_as_json(self):
        source = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        self.assertNotIn(".then((response) => response.json())", source)
        self.assertIn("JSON.parse(text)", source)

    def test_no_remote_resources_and_no_inline_scripts(self):
        # CSP 只允许同源脚本与样式：页面不能依赖外链，也不能有内联脚本和内联事件
        import re
        self.assertIsNone(re.search(r'(src|href)="https?://', self.index))
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>\S", self.index))
        self.assertIsNone(re.search(r"\son[a-z]+=\"", self.index))
        self.assertIsNone(re.search(r"<style", self.index))

    def test_vibe_terms_vocabulary_is_complete_and_consistent(self):
        import json
        vocab_path = WEB_DIR / "assets" / "vibe-terms.json"
        self.assertTrue(vocab_path.is_file(), "缺少内置提示词词库 assets/vibe-terms.json")
        data = json.loads(vocab_path.read_text(encoding="utf-8"))
        categories = data.get("categories", [])
        self.assertEqual(len(categories), 12)
        subcats = [sub for cat in categories for sub in cat.get("children", [])]
        self.assertEqual(len(subcats), 39)
        subcat_ids = {sub["id"] for sub in subcats}
        seen_primary = {}
        for cat in categories:
            self.assertTrue(cat.get("name"), cat)
            for sub in cat.get("children", []):
                self.assertTrue(sub.get("terms"), sub["id"])
                for entry in sub["terms"]:
                    term = (entry.get("term") or "").strip()
                    self.assertTrue(term, sub["id"])
                    key = term.lower()
                    self.assertNotIn(key, seen_primary, f"主词条重复：{term}")
                    seen_primary[key] = sub["id"]
        self.assertGreaterEqual(len(seen_primary), 400)
        # 校验关键锚点词与 6 个跨分类交叉引用都指向真实主定义与合法二级分类
        cross_refs = data.get("crossRefs", {})
        for anchor, expected_primary, expected_targets in (
            ("CLS", "5.1", ["3.3"]),
            ("empty state", "2.2", ["2.3", "3.2"]),
            ("optimistic UI", "2.1", ["2.2", "6.1"]),
            ("contract test", "9.2", ["7.1"]),
            ("feature flag", "8.1", ["1.1"]),
            ("prompt injection", "11.1", ["10.1"]),
        ):
            self.assertEqual(seen_primary.get(anchor.lower()), expected_primary, anchor)
            self.assertEqual(cross_refs.get(anchor.lower()), expected_targets, anchor)
        for term, targets in cross_refs.items():
            self.assertIn(term.lower(), seen_primary, term)
            for target in targets:
                self.assertIn(target, subcat_ids, (term, target))


if __name__ == "__main__":
    unittest.main()
