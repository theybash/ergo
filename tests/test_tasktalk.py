"""A task's history: the bracketed message, the agent's answer after it, and the task's log."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from commandcenter import tasktalk


class History(unittest.TestCase):
    def test_tagged_message_gets_the_next_answer_and_the_log(self):
        tid = "8b87e7f84d"
        rows = [
            {"type": "user", "timestamp": "2026-11-15T06:00:00Z",
             "message": {"content": "[Thread t1 · Night]\n[About his own task 8b87e7f84d: keep or revert]\n\nWhat's in it"}},
            {"type": "assistant", "timestamp": "2026-11-15T06:00:05Z",
             "message": {"content": [{"type": "text", "text": "Let me look."}, {"type": "tool_use", "id": "x", "name": "Bash", "input": {}}]}},
            {"type": "user", "timestamp": "2026-11-15T06:00:06Z",
             "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "content": "[About his own task 8b87e7f84d: quoted]"}]}},
            {"type": "assistant", "timestamp": "2026-11-15T06:00:09Z",
             "message": {"content": [{"type": "text", "text": "Four changes."}]}},
            {"type": "user", "timestamp": "2026-11-15T06:05:00Z", "message": {"content": "something else"}},
            {"type": "assistant", "timestamp": "2026-11-15T06:05:02Z", "message": {"content": [{"type": "text", "text": "Not about it."}]}},
        ]
        with tempfile.TemporaryDirectory() as d:
            session = Path(d) / "s.jsonl"
            session.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            log = Path(d) / "tasks.jsonl"
            log.write_text(json.dumps({"event": "mine", "id": tid, "by": "creator", "at": 1794536694.0}) + "\n")
            task = {"id": tid, "agent": "owner", "owner": "creator"}
            with mock.patch.object(tasktalk.tasks, "get", return_value=task), \
                    mock.patch.object(tasktalk.tasks, "_log_file", return_value=log), \
                    mock.patch.object(tasktalk.tasks, "_name", return_value="Nova"), \
                    mock.patch.object(tasktalk.registry, "get", return_value={"id": "creator", "name": "Nova"}), \
                    mock.patch.object(tasktalk.transcript, "session_file", return_value=session), \
                    mock.patch.object(tasktalk, "_reminders", return_value=[]):
                got = tasktalk.history(tid)
        self.assertEqual([(r["kind"], r["text"]) for r in got["rows"]],
                         [("event", "Nova added this"), ("his", "What's in it"), ("agent", "Four changes.")])


if __name__ == "__main__":
    unittest.main()
