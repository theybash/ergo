"""Threads in an agent's chat (commandcenter/threads.py), and a job tagged to one."""

import json
import pathlib
import shutil
import tempfile
import time
import unittest

from commandcenter import config, cron, server, threads, transcript
from tests.harness import Case


class Threads(unittest.TestCase):
    def setUp(self):
        self.var, config.VAR = config.VAR, pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(setattr, config, "VAR", self.var)
        self.addCleanup(shutil.rmtree, config.VAR, True)

    def test_a_thread_waits_closes_and_tags_its_jobs_with_its_title(self):
        t = threads.open_thread("nova", "Desktop control", steps=["Audit", "Mocks", "Build"])
        self.assertEqual(threads.open_thread("nova", "desktop control")["id"], t["id"])
        threads.update("nova", t["id"], step=2, waiting={"question": "Pick one", "options": ["A", "B"]})
        other = threads.open_thread("nova", "Music")
        self.assertEqual([x["id"] for x in threads.listing("nova")], [t["id"], other["id"]])

        job = {"agent": "nova", "thread": t["id"]}
        self.assertEqual(cron._tagged(job, "run it"), f"[Thread {t['id']} · Desktop control · Build 3/3]\nrun it")
        self.assertEqual(cron._tagged({"agent": "nova"}, "run it"), "run it")

        done = threads.close("nova", t["id"], "Built A")
        self.assertEqual((done["state"], done["step"], done["waiting"]), ("closed", 3, None))
        self.assertEqual(threads.listing("nova")[0]["id"], other["id"])


    def test_open_and_reopen_respect_the_limit_without_blocking_an_existing_thread(self):
        closed = threads.open_thread("nova", "Old topic")
        threads.close("nova", closed["id"])
        opened = [threads.open_thread("nova", f"Topic {i}") for i in range(threads.MAX_OPEN)]
        self.assertEqual(threads.open_thread("nova", "Topic 0")["id"], opened[0]["id"])
        self.assertEqual(threads.reopen("nova", opened[0]["id"])["state"], "open")
        with self.assertRaises(ValueError):
            threads.reopen("nova", closed["id"])
        threads.close("nova", opened[-1]["id"])
        self.assertEqual(threads.reopen("nova", closed["id"])["state"], "open")

    def test_a_thread_reads_only_its_own_turns_and_keeps_up_as_the_chat_grows(self):
        chat = config.VAR / "chat.jsonl"
        orig = transcript.session_file
        transcript.session_file = lambda rec: chat
        self.addCleanup(setattr, transcript, "session_file", orig)

        def he(text):
            return {"type": "user", "message": {"role": "user", "content": text}}

        def says(text):
            return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}

        def write(*entries):
            with open(chat, "a") as fh:
                fh.writelines(json.dumps(e) + "\n" for e in entries)

        use = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "u1", "name": "mcp__platform__thread_use", "input": {"thread": "t000002"}}]}}
        write(he("hello"), says("hi"),
              he("[Thread t000001 · Desk]\nmake it big"), says("made it big"),
              he("and the music?"), use, says("music is on"),
              he("bye"), says("bye"))
        rows = threads.messages("nova", {}, "t000001")["messages"]
        self.assertEqual([r["text"] for r in rows], ["[Thread t000001 · Desk]\nmake it big", "made it big"])
        self.assertEqual([r["text"] for r in threads.messages("nova", {}, "t000002")["messages"]
                          if r["kind"] == "text"], ["and the music?", "music is on"])

        # The turn still running shows once it is tagged; only the new lines are read.
        write(he("[Thread t000001]\nsmaller"))
        rows = threads.messages("nova", {}, "t000001")["messages"]
        self.assertEqual([r["text"] for r in rows][-1], "[Thread t000001]\nsmaller")
        self.assertEqual(len({r["pos"] for r in rows}), 3)
        self.assertIsNone(threads.messages("nova", {"engine": "codex"}, "t000001"))

    def test_thread_signal_only_uses_agent_replies_assigned_to_a_thread(self):
        chat = config.VAR / "chat.jsonl"
        orig = transcript.session_file
        transcript.session_file = lambda rec: chat
        self.addCleanup(setattr, transcript, "session_file", orig)

        def add(kind, text, second):
            row = {"type": kind, "timestamp": f"2026-11-20T01:00:{second:02d}Z",
                   "message": {"content": [{"type": "text", "text": text}]}}
            with chat.open("a") as handle:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")

        add("user", "[Thread t000001] First question", 1)
        add("assistant", "First answer", 2)
        a = threads.reply_times("nova", {})
        self.assertEqual(set(a), {"t000001"})
        add("user", "[Thread t000002] Second question", 3)
        self.assertEqual(threads.reply_times("nova", {}), a)
        add("assistant", "Second answer", 4)
        add("user", "General question", 5)
        add("assistant", "General answer", 6)
        updated = threads.reply_times("nova", {})
        self.assertEqual(updated, {**a, "t000002": a["t000001"] + 2})

    def test_the_switch_is_global_and_read_times_stay_per_agent(self):
        thread = threads.open_thread("nova", "Shared thread")
        self.assertIsNone(threads.signals("nova")["enabled_at"])
        enabled = threads.signals(change={"on": True})
        self.assertIsNotNone(enabled["enabled_at"])
        self.assertEqual(threads.signals(change={"on": True}), enabled)
        at = time.time()
        expected = threads.signals("nova", {"read": thread["id"], "at": at})
        threads.signals("nova", {"read": thread["id"], "at": at - 2})
        self.assertEqual(threads.signals("nova"), expected)
        self.assertEqual(threads.signals("other")["enabled_at"], enabled["enabled_at"])
        self.assertEqual(threads.signals("other")["seen"], {})
        threads.signals(change={"on": False})
        self.assertIsNone(threads.signals("nova")["enabled_at"])
        self.assertEqual(threads.signals("nova")["seen"], expected["seen"])


class Routes(Case):
    def test_thread_routes_keep_each_agent_with_its_own_thread(self):
        self.agent("assistant")
        self.agent("nova")
        thread = threads.open_thread("assistant", "Personal thread")
        handler = object.__new__(server.Handler)
        handler.allowed = lambda: True
        handler.fail = lambda message, status: status
        handler.send_json = lambda value: value
        handler.headers = {"X-Platform-Agent": "nova"}
        base = "/api/agents/assistant/threads"
        for path in (base, f"{base}/{thread['id']}/messages"):
            handler.path = path
            self.assertEqual(handler.do_GET(), 403)
        self.assertEqual(handler.thread_route("assistant", thread["id"], {"close": True}), 403)
        handler.headers = {"X-Platform-Agent": "assistant"}
        handler.path = base
        self.assertEqual(handler.do_GET()["threads"][0]["id"], thread["id"])
        got = handler.thread_route("assistant", thread["id"], {"status": "Working"})
        self.assertEqual(got["status"], "Working")


if __name__ == "__main__":
    unittest.main()
