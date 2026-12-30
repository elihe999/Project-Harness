#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AtomCode 本地会话目录只读解析、按 prompt 认领与进度汇总测试（全部用临时目录，不碰真实 ~/.atomcode）。"""
import json
import tempfile
import unittest
from pathlib import Path

from project_harness import atomcode_sessions
from project_harness.storage import normalize_workspace_path

SID_OLD = "11111111-1111-4111-8111-111111111111"
SID_NEW = "22222222-2222-4222-8222-222222222222"
SID_OTHER = "33333333-3333-4333-8333-333333333333"


def ev_line(seq, event):
    return json.dumps({"seq": seq, "at": 1789868492408 + seq, "event": event}, ensure_ascii=False)


class AtomCodeSessionsTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "sessions"
        self.root.mkdir()
        self.ws = Path(tmp.name) / "workspace" / "demo"

    def make_session(
        self, sid, working_dir=None, name=None, prompt=None, fmt="index", created_ms=1789868492408,
        broken_tail=False,
    ):
        folder = self.root / "abcd1234abcd1234"
        folder.mkdir(exist_ok=True)
        meta = {
            "v": 1,
            "id": sid,
            "name": name or f"session-{sid[:8]}",
            "working_dir": str(working_dir if working_dir is not None else self.ws),
            "created_at": created_ms,
            "updated_at": created_ms + 5000,
            "turn_count": 1 if prompt else 0,
            "message_count": 2 if prompt else 0,
            "format_version": 15,
        }
        suffix = ".index" if fmt == "index" else ".meta"
        (folder / f"{sid}{suffix}").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
        if prompt is not None:
            if fmt == "index":
                lines = [json.dumps({"header": {"version": 15, "id": sid}}, ensure_ascii=False)]
                if prompt:
                    lines.append(ev_line(1, {"kind": "turn_start", "turn": 1}))
                    lines.append(ev_line(2, {"kind": "user_message", "turn": 1, "text": prompt}))
                text = "\n".join(lines) + "\n"
                if broken_tail:
                    text += '{"seq": 3, "event": {"kind": "user_mess'
                (folder / f"{sid}.events").write_text(text, encoding="utf-8")
            else:
                (folder / f"{sid}.jsonl").write_text(
                    json.dumps({"session_id": sid, "turn_id": 1, "user": prompt}, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
        return folder

    def append_event(self, folder, sid, seq, event):
        with (folder / f"{sid}.events").open("a", encoding="utf-8") as handle:
            handle.write(ev_line(seq, event) + "\n")

    def test_session_ids_for_workspace_normalizes_path_and_ignores_invalid(self):
        self.make_session(SID_OLD)
        self.make_session(SID_OTHER, working_dir=str(self.tmp_other()))
        # 同 id 的 .meta 与 .index 只算一次
        folder = self.root / "abcd1234abcd1234"
        meta_text = (folder / f"{SID_OLD}.index").read_text(encoding="utf-8")
        (folder / f"{SID_OLD}.meta").write_text(meta_text, encoding="utf-8")
        # 非法 id / 非 JSON 文件被忽略
        bad_dir = self.root / "badbadbadbadbad0"
        bad_dir.mkdir()
        (bad_dir / "bad.meta").write_text("{broken", encoding="utf-8")
        (folder / "not-a-uuid.index").write_text(
            json.dumps({"id": "not-a-uuid", "working_dir": str(self.ws)}), encoding="utf-8"
        )
        ids = atomcode_sessions.session_ids_for_workspace(
            str(self.ws).upper() + "/", self.root
        )
        self.assertEqual(ids, {SID_OLD})
        self.assertEqual(normalize_workspace_path(str(self.ws)), atomcode_sessions._norm_dir(str(self.ws)))

    def tmp_other(self):
        path = Path(self.root).parent / "other-ws"
        path.mkdir(exist_ok=True)
        return path

    def test_missing_root_returns_empty(self):
        missing = self.root / "nope"
        self.assertEqual(atomcode_sessions.session_ids_for_workspace(str(self.ws), missing), set())
        self.assertIsNone(atomcode_sessions.find_matching_session(set(), str(self.ws), "hi", missing))

    def test_find_matching_session_ignores_snapshot_and_other_prompt(self):
        # 启动前就存在的旧会话：即便 prompt 一样也不能认领
        self.make_session(SID_OLD, prompt="请实现登录")
        folder = self.make_session(SID_OTHER, prompt="用户手动开的另一个问题", created_ms=1789868500000)
        self.assertIsNone(
            atomcode_sessions.find_matching_session({SID_OLD}, str(self.ws), "请实现登录", self.root)
        )
        # 再冒出真正属于本次启动的会话：排在别人前面创建也能靠 prompt 认出来
        self.make_session(SID_NEW, prompt="请实现登录\n\n验收：跑通测试", created_ms=1789868510000)
        self.assertIsNotNone(folder)
        matched = atomcode_sessions.find_matching_session(
            {SID_OLD}, str(self.ws), "请实现登录\r\n\r\n验收：跑通测试", self.root
        )
        self.assertEqual(matched, SID_NEW)

    def test_find_matching_waits_for_first_user_message_flush(self):
        folder = self.make_session(SID_NEW, prompt=None)
        self.assertIsNone(
            atomcode_sessions.find_matching_session(set(), str(self.ws), "请实现登录", self.root)
        )
        with (folder / f"{SID_NEW}.events").open("a", encoding="utf-8") as handle:
            handle.write(ev_line(1, {"kind": "turn_start", "turn": 1}) + "\n")
            handle.write(ev_line(2, {"kind": "user_message", "turn": 1, "text": "请实现登录"}) + "\n")
        self.assertEqual(
            atomcode_sessions.find_matching_session(set(), str(self.ws), "请实现登录", self.root),
            SID_NEW,
        )

    def test_broken_last_line_does_not_break_matching_and_legacy_jsonl_supported(self):
        self.make_session(SID_NEW, prompt="  请  实现\n登录  ", broken_tail=True)
        self.assertEqual(
            atomcode_sessions.find_matching_session(set(), str(self.ws), "请 实现 登录", self.root),
            SID_NEW,
        )
        legacy_sid = "44444444-4444-4444-8444-444444444444"
        self.make_session(legacy_sid, prompt="旧格式任务", fmt="meta", working_dir=self.tmp_other())
        self.assertEqual(
            atomcode_sessions.find_matching_session(
                set(), str(self.tmp_other()), "旧格式任务", self.root
            ),
            legacy_sid,
        )

    def test_read_progress_tracks_tools_approval_todos_usage_and_turn_end(self):
        folder = self.make_session(SID_NEW, prompt="实现 SSE", name="实现 SSE")
        self.append_event(folder, SID_NEW, 3, {
            "kind": "usage", "turn": 1, "round": 1,
            "usage": {"prompt": 1000, "completion": 120, "cached": 400},
        })
        self.append_event(folder, SID_NEW, 4, {
            "kind": "tool_started", "turn": 1, "round": 1,
            "call": {"id": "c1", "name": "bash", "arguments": json.dumps({"command": "python -m unittest"})},
        })
        (folder / f"{SID_NEW}.todos").write_text(json.dumps({
            "todos": [
                {"content": "写接口", "status": "completed"},
                {"content": "跑测试", "status": "in_progress"},
            ]
        }, ensure_ascii=False), encoding="utf-8")

        progress = atomcode_sessions.read_progress(SID_NEW, self.root)
        self.assertEqual(progress["phase"], "running_tool")
        self.assertEqual(progress["last_tool"], {"name": "bash", "summary": "python -m unittest"})
        self.assertEqual(progress["usage"], {"prompt": 1000, "completion": 120, "cached": 400})
        self.assertEqual(progress["todo_total"], 2)
        self.assertEqual(progress["todo_done"], 1)

        # 工具没跑完就触发审批 -> 优先显示等待审批
        self.append_event(folder, SID_NEW, 5, {
            "kind": "asked", "turn": 1,
            "question": {"prompt": "Allow `bash` to run?", "options": []},
        })
        progress = atomcode_sessions.read_progress(SID_NEW, self.root)
        self.assertEqual(progress["phase"], "waiting_approval")
        self.assertIn("Allow", progress["pending_question"])

        # 回答 + 工具报错结果 + 回复 + turn_end
        self.append_event(folder, SID_NEW, 6, {"kind": "answered", "turn": 1})
        self.append_event(folder, SID_NEW, 7, {
            "kind": "tool_result_logged", "turn": 1, "call_id": "c1", "content": "1 failed", "is_error": True,
        })
        self.append_event(folder, SID_NEW, 8, {
            "kind": "assistant_message", "turn": 1, "round": 2, "text": "测试有 1 个失败，我来修一下",
        })
        self.append_event(folder, SID_NEW, 9, {"kind": "turn_end", "turn": 1, "stop": "Stopped"})
        progress = atomcode_sessions.read_progress(SID_NEW, self.root)
        self.assertEqual(progress["phase"], "turn_done")
        self.assertEqual(progress["pending_question"], "")
        self.assertEqual(progress["tool_error_count"], 1)
        self.assertEqual(progress["last_assistant"], "测试有 1 个失败，我来修一下")
        self.assertEqual(progress["name"], "实现 SSE")

    def test_read_progress_rejects_bad_ids_and_handles_missing_files(self):
        self.assertIsNone(atomcode_sessions.read_progress("../evil", self.root))
        self.assertIsNone(atomcode_sessions.read_progress(SID_OTHER, self.root))
        # 只有 .events 还没有元数据文件时也能汇总
        folder = self.root / "ffffffffffffffff"
        folder.mkdir()
        (folder / f"{SID_NEW}.events").write_text(
            ev_line(1, {"kind": "turn_start", "turn": 1}) + "\n", encoding="utf-8"
        )
        progress = atomcode_sessions.read_progress(SID_NEW, self.root)
        self.assertEqual(progress["phase"], "thinking")
        self.assertEqual(progress["todo_total"], 0)


if __name__ == "__main__":
    unittest.main()
