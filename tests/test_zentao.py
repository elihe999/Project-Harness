#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""禅道同步的单元测试：客户端请求/规范化、存储来源表、桥接层配置与创建。"""
import io
import inspect
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from project_harness import zentao
from project_harness.bridge import Api
from project_harness.storage import Store


def _response(payload):
    body = json.dumps(payload).encode("utf-8")

    class _R:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return body

    return _R()


class ZentaoClientTestCase(unittest.TestCase):
    def test_url_join_variants(self):
        self.assertEqual(zentao._url("http://h", "/projects"), "http://h/api.php/v1/projects")
        self.assertEqual(
            zentao._url("http://h/api.php/v1", "/projects"), "http://h/api.php/v1/projects"
        )
        self.assertEqual(zentao._url("http://h/", "/projects"), "http://h/api.php/v1/projects")

    def test_rows_shapes(self):
        self.assertEqual(len(zentao._rows([{"id": 1}], "x")), 1)
        self.assertEqual(len(zentao._rows({"stories": [{"id": 1}]}, "stories")), 1)
        self.assertEqual(len(zentao._rows({"data": [{"id": 2}]}, "x")), 1)
        self.assertEqual(zentao._rows({}, "x"), [])

    def test_normalize_story(self):
        # 规范化输出 = 四段正文 + 六个筛选用字段（缺失一律空串）
        self.assertEqual(
            zentao._normalize_story({"id": 1, "title": "t", "spec": "d", "verify": "v"}),
            {"id": "1", "title": "t", "description": "d", "outcome": "v",
             "priority": "", "assigned_to": "", "status": "", "module": "",
             "est_started": "", "deadline": ""},
        )

    def test_normalize_story_filter_fields(self):
        out = zentao._normalize_story({
            "id": 5, "title": "t", "pri": 1,
            "assignedTo": {"account": "zhangsan"}, "status": "active",
            "module": {"name": "模块A", "id": 7},
            "estStarted": "2026-12-26 00:00:00", "deadline": "2026-12-30",
        })
        self.assertEqual(out["priority"], "1")
        self.assertEqual(out["assigned_to"], "zhangsan")  # dict 取 account
        self.assertEqual(out["status"], "active")
        self.assertEqual(out["module"], "模块A")  # dict 取 name
        self.assertEqual(out["est_started"], "2026-12-26")  # 截成日期
        self.assertEqual(out["deadline"], "2026-12-30")

    def test_normalize_test_filter_fields(self):
        out = zentao._normalize_test({
            "id": 9, "name": "x", "pri": "2", "assignedTo": "lisi",
            "status": "wait", "module": 8, "begin": "2026-12-25", "end": "0000-00-00",
        })
        self.assertEqual(out["priority"], "2")
        self.assertEqual(out["assigned_to"], "lisi")  # 字符串直取
        self.assertEqual(out["status"], "wait")
        self.assertEqual(out["module"], "8")  # 数字转字符串
        self.assertEqual(out["est_started"], "2026-12-25")  # 测试单用 begin 兜底
        self.assertEqual(out["deadline"], "")  # 占位日期归空

    def test_normalize_test_steps(self):
        out = zentao._normalize_test({"id": 2, "title": "x", "steps": [{"desc": "a", "expect": "b"}]})
        self.assertEqual(out["description"], "1. a → b")
        self.assertEqual(out["outcome"], "")

    def test_http_error_kinds(self):
        e404 = urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b"{}"))
        self.assertEqual(zentao._http_error(e404).kind, "not_found")
        e401 = urllib.error.HTTPError("u", 401, "au", {}, io.BytesIO(b"{}"))
        self.assertEqual(zentao._http_error(e401).kind, "auth")
        e500 = urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO(b"{}"))
        self.assertEqual(zentao._http_error(e500).kind, "api")

    def test_request_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("boom")):
            with self.assertRaises(zentao.ZentaoError) as ctx:
                zentao.request("http://h", "GET", "/projects", token="t")
        self.assertEqual(ctx.exception.kind, "network")

    def test_request_ok_json(self):
        resp = _response({"projects": [{"id": 1, "name": "p"}]})
        with mock.patch("urllib.request.urlopen", return_value=resp):
            data = zentao.request("http://h", "GET", "/projects", token="t")
        self.assertEqual(data["projects"][0]["name"], "p")

    def test_login_missing_token(self):
        with mock.patch("urllib.request.urlopen", return_value=_response({"nope": 1})):
            with self.assertRaises(zentao.ZentaoError):
                zentao.login("http://h", "a", "p")

    def test_object_detail_bad_type(self):
        with self.assertRaises(zentao.ZentaoError) as ctx:
            zentao.object_detail("http://h", "t", "1", "bug", "2")
        self.assertEqual(ctx.exception.kind, "config")

    def test_object_detail_uses_top_level_paths(self):
        # 需求 / 测试单详情都是顶级资源路径，不挂在 /projects/{project_id} 下
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            return _response({"id": 5, "title": "需求A", "spec": "d", "verify": "v"})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = zentao.object_detail("http://h", "tok", "7", "story", "5")
        self.assertEqual(captured["url"], "http://h/api.php/v1/stories/5")
        self.assertEqual(
            (out["title"], out["description"], out["outcome"]), ("需求A", "d", "v")
        )

        def fake_urlopen_test(req, timeout=None):
            captured["url"] = req.full_url
            return _response({"id": 9, "name": "测试单A", "desc": "步骤"})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen_test):
            out = zentao.object_detail("http://h", "tok", "7", "test", "9")
        self.assertEqual(captured["url"], "http://h/api.php/v1/testtasks/9")
        self.assertEqual((out["title"], out["description"]), ("测试单A", "步骤"))

    def test_projects_parses_rows(self):
        resp = _response({"projects": [{"id": 7, "name": "研发"}]})
        with mock.patch("urllib.request.urlopen", return_value=resp):
            rows = zentao.projects("http://h", "tok")
        self.assertEqual(rows, [{"id": "7", "name": "研发"}])


class ZentaoStorageTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "s.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("P")

    def test_source_none_is_plain_item(self):
        item = self.store.create_work_item(self.project.id, "普通")
        self.assertIsNone(self.store.zentao_link(item.id))

    def test_source_recorded_and_cascade(self):
        item = self.store.create_work_item(
            self.project.id, "同步", source={
                "zt_project_id": "1", "zt_project_name": "项目1",
                "object_type": "story", "object_id": "5", "object_title": "需求A",
            },
        )
        link = self.store.zentao_link(item.id)
        self.assertIsNotNone(link)
        self.assertEqual(link["zt_project_name"], "项目1")
        self.assertIn(item.id, self.store.zentao_links(self.project.id))
        self.store.purge_work_item(item.id)
        self.assertIsNone(self.store.zentao_link(item.id))

    def test_password_sealed(self):
        self.store.set_setting("zentao_password", "secret-pw")
        self.assertEqual(self.store.get_settings()["zentao_password"], "secret-pw")
        conn = sqlite3.connect(self.store.db_path)
        try:
            raw = conn.execute(
                "SELECT value FROM settings WHERE key='zentao_password'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(raw.startswith("enc:"))
        self.assertNotEqual(raw, "secret-pw")


class ZentaoBridgeTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "z.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store)
        self.project = self.store.create_project("P")
        self._env = os.environ.pop("ZENTAO_URL", None)

    def tearDown(self):
        if self._env is not None:
            os.environ["ZENTAO_URL"] = self._env

    def test_status_no_secret(self):
        st = self.api.zentao_status()
        self.assertTrue(st["ok"])
        self.assertFalse(st["has_url"])
        self.assertNotIn("password", st)

    def test_config_prefers_local_then_env(self):
        os.environ["ZENTAO_URL"] = "http://env"
        self.store.set_setting("zentao_url", "http://local")
        self.store.set_setting("zentao_account", "a")
        self.store.set_setting("zentao_password", "p")
        cfg = self.api._zentao_config()
        self.assertEqual((cfg["effective"], cfg["source"]), ("http://local", "local"))
        self.store.set_setting("zentao_url", "")
        cfg = self.api._zentao_config()
        self.assertEqual((cfg["effective"], cfg["source"]), ("http://env", "env"))

    def test_config_missing_when_both_empty(self):
        with self.assertRaises(zentao.ZentaoError) as ctx:
            self.api._zentao_config()
        self.assertEqual(ctx.exception.kind, "config")

    def test_config_env_invalid(self):
        os.environ["ZENTAO_URL"] = "ftp://bad"
        with self.assertRaises(zentao.ZentaoError) as ctx:
            self.api._zentao_config()
        self.assertEqual(ctx.exception.kind, "invalid_url")

    def test_save_config_auth_failure(self):
        boom = zentao.ZentaoError("bad", kind="auth")
        with mock.patch.object(zentao, "login", side_effect=boom):
            result = self.api.zentao_save_config("http://z", "a", "p")
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "zentao_auth")
        self.assertFalse(self.api.zentao_status()["connected"])

    def test_save_config_ok_encrypts(self):
        with mock.patch.object(zentao, "login", return_value="tok"):
            result = self.api.zentao_save_config("http://z", "a", "pw")
        self.assertTrue(result["ok"])
        self.assertTrue(result["status"]["connected"])
        conn = sqlite3.connect(self.store.db_path)
        try:
            raw = conn.execute(
                "SELECT value FROM settings WHERE key='zentao_password'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(raw.startswith("enc:"))

    def test_create_item_records_source(self):
        result = self.api.zentao_create_item(self.project.id, {
            "type": "bug", "title": "需求A",
            "source": {
                "zt_project_id": "1", "zt_project_name": "项目1",
                "object_type": "story", "object_id": "5", "object_title": "需求A",
            },
        })
        self.assertTrue(result["ok"])
        self.assertEqual(result["item"]["type"], "bug")
        src = self.api.zentao_item_source(result["item"]["id"])["source"]
        self.assertEqual(src["zt_project_name"], "项目1")

    def test_public_methods_use_named_params(self):
        names = (
            "zentao_status", "zentao_save_config", "zentao_clear_config", "zentao_projects",
            "zentao_stories", "zentao_tests", "zentao_object_detail", "zentao_create_item",
            "zentao_item_source",
        )
        for name in names:
            self.assertEqual(inspect.getfullargspec(getattr(self.api, name)).args[0], "self", name)


if __name__ == "__main__":
    unittest.main()