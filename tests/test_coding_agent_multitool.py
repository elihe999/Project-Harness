# -*- coding: utf-8 -*-
"""CodingTaskManager 对 OpenCode / Codex 原生会话认领与 agent_progress 分发测试（临时库，不碰真实数据）。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from project_harness import codex_sessions, opencode_sessions
from project_harness.coding_tasks import CodingTaskManager
from project_harness.storage import Store

OC_SID = "ses_mt11111111111111"
OC_OLD = "ses_mt00000000000000"
CX_SID = "019ff528-e66e-7470-a6d9-100f10a59182"


class _FakeSession:
    def __init__(self, pid):
        self.pid = pid
        self.exit_code = None
        self._alive = True

    def drain(self):
        return "", self._alive

    def write(self, data):
        pass

    def interrupt(self):
        pass

    def resize(self, cols, rows):
        pass

    def close(self):
        self._alive = False


class MultiToolBindTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.store = Store(self.tmp / "ph.db")
        self.addCleanup(self.store.close)
        self.project = self.store.create_project("多工具")
        self.ws = self.tmp / "repo"
        self.ws.mkdir()
        self.item1 = self.store.create_work_item(self.project.id, "需求1")
        self.item2 = self.store.create_work_item(self.project.id, "需求2")
        self.item3 = self.store.create_work_item(self.project.id, "需求3")

        self.oc_db = self.tmp / "opencode" / "opencode.db"
        self.oc_db.parent.mkdir()
        con = sqlite3.connect(self.oc_db)
        con.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT, title TEXT, parent_id TEXT, time_created INTEGER, time_updated INTEGER)")
        con.execute("CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, seq INTEGER, type TEXT, time_created INTEGER, data TEXT)")
        con.execute("CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, time_created INTEGER, data TEXT)")
        con.execute("CREATE TABLE todo (session_id TEXT, content TEXT, status TEXT, position INTEGER)")
        con.commit()
        con.close()

        self.cx_home = self.tmp / ".codex"
        self.cx_home.mkdir()
        con = sqlite3.connect(self.cx_home / "state_5.sqlite")
        con.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT, title TEXT, first_user_message TEXT, created_at_ms INTEGER, updated_at_ms INTEGER)")
        con.commit()
        con.close()

        self.sessions = []
        self.manager = CodingTaskManager(
            self.store,
            spawn=self._spawn,
            resolve=self._resolve,
            autostart=False,
            opencode_db_path=self.oc_db,
            codex_home=self.cx_home,
            agent_sessions_dir=self.tmp / "atomcode_sessions",
        )
        self.addCleanup(self.manager.shutdown)
        self.on_spawn = None

    def _spawn(self, argv, cwd):
        session = _FakeSession(7000 + len(self.sessions))
        self.sessions.append(session)
        if self.on_spawn is not None:
            self.on_spawn(argv, session)
        return session

    def _resolve(self, tool_key, prompt):
        return {"ok": True, "exe": tool_key, "argv": [tool_key, "-p", prompt]}

    def _add_oc_session(self, sid, prompt, created=1000):
        con = sqlite3.connect(self.oc_db)
        con.execute("INSERT INTO session_v2 (id, directory, title, time_created, time_updated) VALUES (?, ?, ?, ?, ?)",
                    (sid, str(self.ws), "oc任务", created, created))
        con.execute("INSERT INTO session_message (id, session_id, seq, type, time_created, data) VALUES (?, ?, 1, 'user', ?, ?)",
                    ("m_" + sid, sid, created + 1, json.dumps({"text": prompt})))
        con.execute("INSERT INTO session_message (id, session_id, seq, type, time_created, data) VALUES (?, ?, 2, 'assistant', ?, ?)",
                    ("a_" + sid, sid, created + 2, json.dumps({"time": {"completed": created + 5}, "finish": "stop"})))
        con.commit()
        con.close()

    def _add_cx_session(self, sid, prompt):
        rp = self.cx_home / "sessions" / "2026" / "12" / "30" / f"rollout-2026-12-30T10-00-00-{sid}.jsonl"
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text("\n".join([
            json.dumps({"timestamp": "2026-12-30T10:00:00Z", "type": "session_meta", "payload": {"id": sid, "cwd": str(self.ws)}}),
            json.dumps({"timestamp": "2026-12-30T10:00:01Z", "type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "做完了"}}),
        ]) + "\n", encoding="utf-8")
        con = sqlite3.connect(self.cx_home / "state_5.sqlite")
        con.execute("INSERT INTO threads (id, rollout_path, cwd, title, first_user_message, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, 1, 2)",
                    (sid, str(rp), "\\\\?\\" + str(self.ws), "cx任务", prompt))
        con.commit()
        con.close()

    def test_opencode_binds_and_exposes_progress(self):
        prompt = "请为工单 REQ-001 实现功能"
        # 启动前已有相同 prompt 会话不能被抢
        self._add_oc_session(OC_OLD, prompt, created=100)

        def on_spawn(argv, session):
            self._add_oc_session(OC_SID, prompt, created=200)

        self.on_spawn = on_spawn
        result = self.manager.start_task(self.item1.id, "opencode", prompt, workspace_path=str(self.ws))
        self.assertTrue(result["ok"])
        task_id = result["task"].id
        self.assertEqual(result["task"].agent_session_id, "")
        internal_sid = result["task"].session_id

        self.manager.tick()
        bound = self.manager.get_task(task_id)
        self.assertEqual(bound.agent_session_id, OC_SID)
        self.assertEqual(bound.session_id, internal_sid)
        log = self.manager.read_log(task_id)
        self.assertEqual(log["agent_progress"]["session_id"], OC_SID)
        self.assertEqual(log["agent_progress"]["phase"], "turn_done")

    def test_codex_binds_and_exposes_progress_and_other_tools_ignored(self):
        prompt = "请修复 BUG-002"
        def on_spawn(argv, session):
            self._add_cx_session(CX_SID, prompt)

        self.on_spawn = on_spawn
        result = self.manager.start_task(self.item2.id, "codex", prompt, workspace_path=str(self.ws))
        self.assertTrue(result["ok"])
        task_id = result["task"].id
        self.manager.tick()
        self.assertEqual(self.manager.get_task(task_id).agent_session_id, CX_SID)
        progress = self.manager.read_log(task_id)["agent_progress"]
        self.assertEqual(progress["session_id"], CX_SID)
        self.assertEqual(progress["last_assistant"], "做完了")

        # 非支持工具（aider）即使库里有同名会话也不绑定、也不读进度
        self.on_spawn = None
        other_prompt = "aider 任务 prompt"
        self._add_oc_session("ses_aider00000000000", other_prompt)
        r3 = self.manager.start_task(self.item3.id, "aider", other_prompt, workspace_path=str(self.ws))
        self.assertTrue(r3["ok"])
        self.manager.tick()
        self.assertEqual(self.manager.get_task(r3["task"].id).agent_session_id, "")
        # 即使手动塞入 agent_session_id，非支持工具也不去读
        self.store.update_coding_task(r3["task"].id, agent_session_id="ses_aider00000000000")
        self.assertIsNone(self.manager.agent_progress(r3["task"].id))


if __name__ == "__main__":
    unittest.main()
