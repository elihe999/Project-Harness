# -*- coding: utf-8 -*-
"""codex_sessions 只读解析测试：state_<N>.sqlite threads + rollout jsonl，过滤系统包装段。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from project_harness import codex_sessions

SID_OLD = "019ff528-e66e-7470-a6d9-100f10a59182"
SID_NEW = "019ff524-e4b9-7480-abd6-9d8fb4e04492"
SID_OTHER = "019ff527-d6c9-7ee2-9297-a23ec3a37032"


def _ev(ts, payload):
    return {"timestamp": ts, "type": "event_msg", "payload": payload}


def _resp(payload):
    return {"timestamp": "2026-12-30T10:00:05Z", "type": "response_item", "payload": payload}


class CodexSessionsTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / ".codex"
        (self.home / "sessions" / "2026" / "12" / "30").mkdir(parents=True)
        self.ws = self.root / "work" / "demo"
        self.ws.mkdir(parents=True)
        self.db = self.home / "state_5.sqlite"
        con = sqlite3.connect(self.db)
        con.execute(
            "CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT, title TEXT, "
            "first_user_message TEXT, tokens_used INTEGER DEFAULT 0, created_at_ms INTEGER, updated_at_ms INTEGER)"
        )
        con.commit()
        con.close()

        # 放一个更旧编号 state_2.sqlite 放诱饵数据，验证选最大编号
        old_db = self.home / "state_2.sqlite"
        ocon = sqlite3.connect(old_db)
        ocon.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, cwd TEXT)")
        ocon.execute("INSERT INTO threads VALUES (?, ?)", (SID_OTHER, str(self.ws)))
        ocon.commit()
        ocon.close()

    def _rollout_path(self, sid):
        return self.home / "sessions" / "2026" / "12" / "30" / f"rollout-2026-12-30T10-00-00-{sid}.jsonl"

    def _add_thread(self, sid, prompt, created=1000, with_rollout=True, extra_lines=None, first_user=None):
        rp = self._rollout_path(sid)
        cwd_prefix = "\\\\?\\" + str(self.ws)
        fu = prompt if first_user is None else first_user
        con = sqlite3.connect(self.db)
        con.execute(
            "INSERT INTO threads (id, rollout_path, cwd, title, first_user_message, tokens_used, created_at_ms, updated_at_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, str(rp), cwd_prefix, "任务标题", fu, 0, created, created + 100),
        )
        con.commit()
        con.close()
        if with_rollout:
            rows = [
                {"timestamp": "2026-12-30T10:00:00Z", "type": "session_meta", "payload": {
                    "id": sid, "session_id": sid, "cwd": str(self.ws), "originator": "codex-tui",
                }},
            ]
            if extra_lines is not None:
                rows.extend(extra_lines)
            rp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        return rp

    def test_workspace_ids_and_bind_skips_wrappers(self):
        self._add_thread(SID_OLD, "已有会话", created=100)
        self.assertEqual(codex_sessions.session_ids_for_workspace(str(self.ws), self.home), {SID_OLD})

        prompt = "请实现 REQ-002 登录功能"
        # first_user_message 留空模拟尚未索引；rollout 里先出现系统包装段 user 再出现真实 prompt
        self._add_thread(SID_NEW, "", created=200, first_user="", extra_lines=[
            _resp({"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "<INSTRUCTIONS>\n你是 Codex\n</INSTRUCTIONS>"}
            ]}),
            _resp({"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "<environment_context>\n<os>windows</os>\n</environment_context>"}
            ]}),
            _ev("2026-12-30T10:00:06Z", {"type": "user_message", "message": prompt}),
        ])
        # 同 prompt 的旧会话在 before_ids 里绝不能被抢
        self.assertEqual(
            codex_sessions.find_matching_session({SID_OLD}, str(self.ws), prompt, self.home), SID_NEW
        )
        # 其它工作目录不认领
        self.assertIsNone(
            codex_sessions.find_matching_session({SID_OLD}, str(self.root / "other"), prompt, self.home)
        )

    def test_read_progress_running_tool_plan_tokens_approval_and_done(self):
        lines = [
            {"timestamp": "2026-12-30T10:00:01Z", "type": "turn_context", "payload": {"turn_id": "t1", "cwd": str(self.ws)}},
            _ev("2026-12-30T10:00:01Z", {"type": "task_started", "turn_id": "t1"}),
            _ev("2026-12-30T10:00:02Z", {"type": "user_message", "message": "改代码"}),
            _resp({"type": "function_call", "call_id": "c1", "name": "update_plan", "arguments": json.dumps({
                "plan": [{"step": "改代码", "status": "in_progress"}, {"step": "跑测试", "status": "pending"}],
            })}),
            _resp({"type": "function_call", "call_id": "c2", "name": "exec_command", "arguments": json.dumps({"cmd": "pytest -q"})}),
            _ev("2026-12-30T10:00:03Z", {"type": "token_count", "info": {"total_token_usage": {
                "input_tokens": 12000, "cached_input_tokens": 8000, "output_tokens": 345,
            }}}),
        ]
        self._add_thread(SID_NEW, "改代码", extra_lines=lines)

        prog = codex_sessions.read_progress(SID_NEW, self.home)
        self.assertEqual(prog["phase"], "running_tool")
        self.assertEqual(prog["last_tool"], {"name": "exec_command", "summary": "pytest -q"})
        self.assertEqual(prog["todo_total"], 2)
        self.assertEqual(prog["usage"], {"prompt": 12000, "completion": 345, "cached": 8000})
        self.assertEqual(prog["turn"], 1)

        # 追加审批请求 -> waiting_approval 并带提示语
        with self._rollout_path(SID_NEW).open("a", encoding="utf-8") as f:
            f.write(json.dumps(_ev("2026-12-30T10:00:04Z", {
                "type": "exec_approval_request", "command": ["pytest", "-q"], "reason": "需要运行测试",
            }), ensure_ascii=False) + "\n")
        prog2 = codex_sessions.read_progress(SID_NEW, self.home)
        self.assertEqual(prog2["phase"], "waiting_approval")
        self.assertIn("测试", prog2["pending_question"])

        # 审批后执行完成 -> turn_done 且有 last_assistant
        with self._rollout_path(SID_NEW).open("a", encoding="utf-8") as f:
            for row in [
                _resp({"type": "function_call_output", "call_id": "c2", "output": "ok"}),
                _resp({"type": "function_call_output", "call_id": "c1", "output": "ok"}),
                {"timestamp": "2026-12-30T10:01:00Z", "type": "event_msg", "payload": {
                    "type": "task_complete", "last_agent_message": "功能已实现并通过测试",
                }},
            ]:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        prog3 = codex_sessions.read_progress(SID_NEW, self.home)
        self.assertEqual(prog3["phase"], "turn_done")
        self.assertEqual(prog3["phase_label"], "本轮已结束")
        self.assertEqual(prog3["last_assistant"], "功能已实现并通过测试")

    def test_turn_aborted_and_rollout_only_fallback(self):
        lines = [
            _ev("2026-12-30T10:00:01Z", {"type": "task_started", "turn_id": "t1"}),
            _ev("2026-12-30T10:00:02Z", {"type": "user_message", "message": "跑一下"}),
            _ev("2026-12-30T10:00:03Z", {"type": "turn_aborted"}),
        ]
        rp = self._add_thread(SID_OLD, "跑一下", with_rollout=False)
        rp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
            {"timestamp": "2026-12-30T10:00:00Z", "type": "session_meta", "payload": {"id": SID_OLD, "cwd": str(self.ws)}},
            *lines,
        ]) + "\n", encoding="utf-8")

        # 不读 threads 表、仅按会话 ID 定位 rollout 也能出进度
        prog = codex_sessions.read_progress(SID_OLD, self.home)
        self.assertIsNotNone(prog)
        self.assertEqual(prog["phase"], "turn_done")
        self.assertEqual(prog["phase_label"], "已中断")
        self.assertIsNone(codex_sessions.read_progress("not-a-uuid", self.home))


if __name__ == "__main__":
    unittest.main()
