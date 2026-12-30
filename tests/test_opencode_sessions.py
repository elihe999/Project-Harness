# -*- coding: utf-8 -*-
"""opencode_sessions 只读解析测试：v2（session_v2 等）优先、兼容 v1 表，绝不写库。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from project_harness import opencode_sessions


SID_OLD = "ses_old000000000000001"
SID_NEW = "ses_new11111111111111"
SID_CHILD = "ses_child22222222222"
SID_OTHER = "ses_other333333333333"
SID_V1 = "ses_v1aaaaaaaaaaaaaa"


def _create_v2_tables(con):
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT, title TEXT, "
        "parent_id TEXT, time_created INTEGER, time_updated INTEGER, idle_outcome TEXT, "
        "tokens_input INTEGER DEFAULT 0, tokens_output INTEGER DEFAULT 0, tokens_cache_read INTEGER DEFAULT 0)"
    )
    con.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, seq INTEGER, "
        "type TEXT, time_created INTEGER, data TEXT)"
    )
    con.execute(
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, "
        "type TEXT, time_created INTEGER, data TEXT, PRIMARY KEY(message_id, ordinal))"
    )
    con.execute(
        "CREATE TABLE todo (session_id TEXT, content TEXT, status TEXT, priority TEXT, position INTEGER)"
    )


def _create_v1_tables(con):
    con.execute(
        "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, title TEXT, parent_id TEXT, "
        "time_created INTEGER, time_updated INTEGER, tokens_input INTEGER DEFAULT 0, "
        "tokens_output INTEGER DEFAULT 0, tokens_cache_read INTEGER DEFAULT 0)"
    )
    con.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute("CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")


def _add_v2_session(con, sid, directory, title="", parent_id=None, created=1000, updated=1000, idle_outcome=None):
    con.execute(
        "INSERT INTO session_v2 (id, directory, title, parent_id, time_created, time_updated, idle_outcome) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sid, directory, title, parent_id, created, updated, idle_outcome),
    )


def _add_v2_message(con, mid, sid, seq, mtype, data, created=1000):
    con.execute(
        "INSERT INTO session_message (id, session_id, seq, type, time_created, data) VALUES (?, ?, ?, ?, ?, ?)",
        (mid, sid, seq, mtype, created, json.dumps(data, ensure_ascii=False)),
    )


def _add_v2_part(con, mid, sid, ordinal, ptype, data, created=1000):
    con.execute(
        "INSERT INTO session_part (message_id, session_id, ordinal, type, time_created, data) VALUES (?, ?, ?, ?, ?, ?)",
        (mid, sid, ordinal, ptype, created, json.dumps(data, ensure_ascii=False)),
    )


class OpenCodeSessionsTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "repo" / "proj"
        self.ws.mkdir(parents=True)
        self.other_ws = self.root / "other"
        self.other_ws.mkdir()
        self.db = self.root / "opencode.db"
        con = sqlite3.connect(self.db)
        _create_v2_tables(con)
        _create_v1_tables(con)
        con.commit()
        con.close()

    def _open_rw(self):
        con = sqlite3.connect(self.db)
        return con

    def test_workspace_ids_normalized_and_top_level_only(self):
        con = self._open_rw()
        fwd = str(self.ws).replace("\\", "/")
        _add_v2_session(con, SID_OLD, fwd, "旧会话")
        _add_v2_session(con, SID_CHILD, fwd, "子代理会话", parent_id=SID_OLD)
        _add_v2_session(con, SID_OTHER, str(self.other_ws), "别的目录")
        con.commit()
        con.close()

        ids = opencode_sessions.session_ids_for_workspace(str(self.ws), self.db)
        self.assertEqual(ids, {SID_OLD})
        self.assertEqual(opencode_sessions.session_ids_for_workspace("", self.db), set())

    def test_find_matching_session_new_and_prompt_and_dir(self):
        prompt = "请按下面的工单完成开发：\n\nREQ-001 用户登录"
        con = self._open_rw()
        _add_v2_session(con, SID_OLD, str(self.ws), "旧会话", created=1000)
        _add_v2_message(con, "m_old", SID_OLD, 1, "user", {"text": prompt}, created=1001)
        con.commit()
        con.close()

        # 只快照 SID_OLD：后来新建 SID_NEW 且 prompt 匹配才认
        before = {SID_OLD}
        con = self._open_rw()
        _add_v2_session(con, SID_CHILD, str(self.ws), "子会话", parent_id=SID_OLD, created=2000)
        _add_v2_message(con, "m_child", SID_CHILD, 1, "user", {"text": prompt}, created=2001)
        _add_v2_session(con, SID_OTHER, str(self.other_ws), "其他目录", created=2100)
        _add_v2_message(con, "m_other", SID_OTHER, 1, "user", {"text": prompt}, created=2101)
        _add_v2_session(con, SID_NEW, str(self.ws), "新会话", created=2200)
        # 刚建会话首条用户消息还没写入 -> 不认
        con.commit()
        con.close()

        self.assertIsNone(opencode_sessions.find_matching_session(before, str(self.ws), prompt, self.db))
        # 不同 prompt 也不认
        con = self._open_rw()
        _add_v2_message(con, "m_new", SID_NEW, 1, "user", {"text": "手动开的另一段对话"}, created=2201)
        con.commit()
        con.close()
        self.assertIsNone(opencode_sessions.find_matching_session(before, str(self.ws), prompt, self.db))

        # 追加正确首条 user 消息（空白换行压缩后一致）后认领成功
        con = self._open_rw()
        con.execute("DELETE FROM session_message WHERE id='m_new'")
        _add_v2_message(con, "m_new2", SID_NEW, 1, "user", {"text": prompt.replace("\n\n", "\n")}, created=2202)
        con.commit()
        con.close()
        self.assertEqual(
            opencode_sessions.find_matching_session(before, str(self.ws), prompt, self.db), SID_NEW
        )
        self.assertEqual(opencode_sessions.first_user_message(SID_NEW, self.db), prompt.replace("\n\n", "\n"))

    def test_read_progress_v2_running_tool_tokens_todos(self):
        con = self._open_rw()
        _add_v2_session(con, SID_NEW, str(self.ws), "编码任务", created=1000, updated=1500)
        _add_v2_message(con, "u1", SID_NEW, 1, "user", {"text": "改一下"}, created=1001)
        _add_v2_message(con, "a1", SID_NEW, 2, "assistant", {
            "time": {"created": 1002, "firstToken": 1010},
            "tokens": {"input": 23523, "output": 124, "reasoning": 152, "cache": {"read": 832, "write": 0}},
        }, created=1002)
        _add_v2_part(con, "a1", SID_NEW, 0, "reasoning", {"text": "想一下"}, created=1003)
        _add_v2_part(con, "a1", SID_NEW, 1, "tool", {
            "type": "tool", "id": "call_1", "name": "write",
            "state": {"status": "running", "input": {"path": "src/login.py", "content": "x"}},
        }, created=1004)
        con.execute("INSERT INTO todo VALUES (?, ?, ?, ?, ?)", (SID_NEW, "改代码", "in_progress", "high", 1))
        con.execute("INSERT INTO todo VALUES (?, ?, ?, ?, ?)", (SID_NEW, "读代码", "completed", "medium", 0))
        con.commit()
        con.close()

        prog = opencode_sessions.read_progress(SID_NEW, self.db)
        self.assertIsNotNone(prog)
        self.assertEqual(prog["session_id"], SID_NEW)
        self.assertEqual(prog["name"], "编码任务")
        self.assertEqual(prog["updated_at_ms"], 1500)
        self.assertEqual(prog["turn"], 1)
        self.assertEqual(prog["phase"], "running_tool")
        self.assertEqual(prog["last_tool"]["name"], "write")
        self.assertIn("src/login.py", prog["last_tool"]["summary"])
        self.assertEqual(prog["usage"], {"prompt": 23523, "completion": 124, "cached": 832})
        self.assertEqual(prog["todo_total"], 2)
        self.assertEqual(prog["todo_done"], 1)
        self.assertEqual(prog["todos"][0]["content"], "读代码")  # 按 position 排

    def test_read_progress_v2_turn_done_interrupted_and_invalid(self):
        con = self._open_rw()
        _add_v2_session(con, SID_NEW, str(self.ws), "完成", created=1000, updated=2000, idle_outcome="succeeded")
        _add_v2_message(con, "u1", SID_NEW, 1, "user", {"text": "做"}, created=1001)
        _add_v2_message(con, "a1", SID_NEW, 2, "assistant", {
            "time": {"created": 1002, "completed": 1090}, "finish": "stop",
        }, created=1002)
        _add_v2_part(con, "a1", SID_NEW, 0, "text", {"type": "text", "text": "已经改完了"}, created=1090)
        _add_v2_message(con, "idle1", SID_NEW, 3, "idle", {"outcome": "succeeded"}, created=1100)
        # v2 有个未关联 assistant 的消息类型 synthetic/user 干扰也不应被算成 assistant 回复
        _add_v2_message(con, "syn1", SID_NEW, 4, "synthetic", {"text": "内部注入"}, created=1101)
        con.commit()
        con.close()

        prog = opencode_sessions.read_progress(SID_NEW, self.db)
        self.assertEqual(prog["phase"], "turn_done")
        self.assertEqual(prog["phase_label"], "本轮已结束")
        self.assertEqual(prog["last_assistant"], "已经改完了")

        con = self._open_rw()
        _add_v2_session(con, SID_OLD, str(self.ws), "中断", created=1000, updated=2000, idle_outcome="interrupted")
        _add_v2_message(con, "u2", SID_OLD, 1, "user", {"text": "做"}, created=1001)
        _add_v2_message(con, "idle2", SID_OLD, 2, "idle", {"outcome": "interrupted"}, created=1100)
        con.commit()
        con.close()
        self.assertEqual(opencode_sessions.read_progress(SID_OLD, self.db)["phase_label"], "已中断")

        self.assertIsNone(opencode_sessions.read_progress("../../etc/passwd", self.db))
        self.assertIsNone(opencode_sessions.read_progress("ses_missing000000", self.db))
        self.assertIsNone(opencode_sessions.read_progress(SID_NEW, self.root / "none.db"))

    def test_v1_tables_only_supported(self):
        con = self._open_rw()
        con.execute("DROP TABLE session_v2")
        con.execute("DROP TABLE session_message")
        con.execute("DROP TABLE session_part")
        con.commit()
        prompt = "旧版提示词"
        con.execute(
            "INSERT INTO session (id, directory, title, time_created, time_updated, tokens_input, tokens_output) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (SID_V1, str(self.ws), "v1 会话", 100, 200, 50, 20),
        )
        con.execute("INSERT INTO message VALUES (?, ?, ?, ?)", ("m_u", SID_V1, 110, json.dumps({"role": "user"})))
        con.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            ("p_u", "m_u", SID_V1, 111, json.dumps({"type": "text", "text": prompt})),
        )
        con.execute("INSERT INTO message VALUES (?, ?, ?, ?)", ("m_a", SID_V1, 120, json.dumps({
            "role": "assistant", "time": {"completed": 190}, "finish": "stop",
        })))
        con.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            ("p_a", "m_a", SID_V1, 121, json.dumps({"type": "text", "text": "v1 完成"})),
        )
        con.commit()
        con.close()

        self.assertEqual(opencode_sessions.session_ids_for_workspace(str(self.ws), self.db), {SID_V1})
        self.assertEqual(opencode_sessions.find_matching_session(set(), str(self.ws), prompt, self.db), SID_V1)
        prog = opencode_sessions.read_progress(SID_V1, self.db)
        self.assertEqual(prog["phase"], "turn_done")
        self.assertEqual(prog["last_assistant"], "v1 完成")
        self.assertEqual(prog["usage"]["prompt"], 50)

    def test_read_only_never_modifies_db(self):
        con = self._open_rw()
        _add_v2_session(con, SID_NEW, str(self.ws), "只读", created=1000)
        con.commit()
        con.close()
        before_bytes = self.db.read_bytes()
        before_mtime = self.db.stat().st_mtime_ns
        opencode_sessions.session_ids_for_workspace(str(self.ws), self.db)
        opencode_sessions.find_matching_session(set(), str(self.ws), "任意", self.db)
        opencode_sessions.read_progress(SID_NEW, self.db)
        self.assertEqual(self.db.read_bytes(), before_bytes)
        self.assertEqual(self.db.stat().st_mtime_ns, before_mtime)
        self.assertFalse(Path(str(self.db) + "-wal").exists())


if __name__ == "__main__":
    unittest.main()
