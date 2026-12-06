"""The feed: agents post typed parts, the app draws each part, and he
marks a post done or skipped."""

from commandcenter import clock, posts
from tests.harness import Case


class Posts(Case):
    def test_a_post_keeps_its_parts_drops_a_bad_link_and_takes_his_mark(self):
        self.agent("scout")
        self.addCleanup(posts.reset)
        heard = []
        posts.on_change(lambda event, payload: heard.append(payload["post"]["id"]))
        got = posts.post("scout", "Weak proof.", kind="HN brief",
                         link={"title": "Fake stats", "url": "javascript:alert(1)", "meta": "326"},
                         draft={"to": "m0rde", "text": "fair question."})
        self.assertEqual(got["link"], {"title": "Fake stats", "meta": "326"}, "no unsafe url")
        self.assertEqual(got["draft"]["text"], "fair question.")
        self.assertEqual(heard, [got["id"]], "pushed on the stream")
        later = posts.post("scout", "One pick.", card={"headline": "Founder's Office"})
        self.assertEqual([p["id"] for p in posts.listing()["posts"]], [later["id"], got["id"]])
        self.assertEqual(posts.mark(got["id"], "done")["state"], "done")
        posts.reset()
        self.assertEqual(posts.listing()["posts"][1]["state"], "done", "read back from the file")
        with self.assertRaises(ValueError):
            posts.post("nobody", "x")

    def test_a_torn_last_line_does_not_swallow_the_next_post(self):
        """A crash mid write leaves a half line. The next post must start on a fresh line."""
        self.agent("scout")
        self.addCleanup(posts.reset)
        first = posts.post("scout", "Before the crash.")
        with open(posts._file(), "ab") as fh:
            fh.write(b'[]\n{"event": "post", "id": "torn", "te\xff')
        posts.reset()
        after = posts.post("scout", "After the crash.")
        posts.reset()
        self.assertEqual([p["id"] for p in posts.listing()["posts"]], [after["id"], first["id"]])

    def test_the_feed_can_ask_for_only_the_last_three_days(self):
        """A short feed window bounds the first read."""
        self.agent("scout")
        self.addCleanup(posts.reset)
        self.addCleanup(clock.unfreeze)
        clock.freeze(1_000_000)
        old = posts.post("scout", "Four days old.")
        clock.advance(4 * 86400)
        new = posts.post("scout", "Today.")
        self.assertEqual([p["id"] for p in posts.listing(100, 3)["posts"]], [new["id"]])
        self.assertEqual(len(posts.listing()["posts"]), 2, "without days, all of them")
        self.assertNotEqual(old["id"], new["id"])

    def test_older_days_load_page_by_page(self):
        """An older page starts at the previous page boundary."""
        self.agent("scout")
        self.addCleanup(posts.reset)
        self.addCleanup(clock.unfreeze)
        clock.freeze(1_000_000)
        oldest = posts.post("scout", "Ten days old.")
        clock.advance(10 * 86400)
        posts.post("scout", "Today.")
        first = posts.listing(100, 3)
        self.assertTrue(first["more"])
        last = posts.listing(100, 3, first["next"])
        self.assertEqual([p["id"] for p in last["posts"]], [oldest["id"]], "the empty week is skipped")
        self.assertFalse(last["more"])

    def test_media_is_kept_safe_and_a_link_gets_its_page_picture(self):
        self.agent("scout")
        self.addCleanup(posts.reset)
        real_fetch, real_spawn = posts._fetch_page, posts._spawn
        posts._fetch_page = lambda url: ('<head><meta content="/og/card.png?a=1&amp;b=2" '
                                         'property="og:image"></head>')
        posts._spawn = lambda fn, *a: fn(*a)
        self.addCleanup(setattr, posts, "_fetch_page", real_fetch)
        self.addCleanup(setattr, posts, "_spawn", real_spawn)
        got = posts.post("scout", "Look.", link={"title": "A page", "url": "https://ex.com/p"},
                         media=[{"url": "https://ex.com/a.jpg"}, {"file": "chart.png", "alt": "c"},
                                {"file": "../../etc/passwd.png"}, {"url": "javascript:x.mp4"},
                                {"file": "clip.mp4"}])
        self.assertEqual(got["media"], [{"kind": "image", "url": "https://ex.com/a.jpg"},
                                        {"kind": "image", "file": "chart.png", "alt": "c"},
                                        {"kind": "video", "file": "clip.mp4"}])
        self.assertEqual(posts.listing()["posts"][0]["link"]["image"],
                         "https://ex.com/og/card.png?a=1&b=2", "the page's own picture")

    def test_a_post_from_a_job_run_keeps_the_job_and_only_a_transcript_in_var(self):
        from commandcenter import config
        self.agent("scout")
        self.addCleanup(posts.reset)
        run = str(config.VAR / "job-runs" / "abc-20261021-090000.jsonl")
        got = posts.post("scout", "A pick.", job="abc", transcript=run)
        self.assertEqual((got["job"], got["transcript"]), ("abc", run))
        self.assertNotIn("transcript", posts.post("scout", "x", transcript="/etc/passwd.jsonl"))

    def test_a_link_file_is_kept_only_for_a_markdown_file_in_its_own_outbox(self):
        from commandcenter import files, registry
        self.agent("scout")
        self.agent("nova")
        self.addCleanup(posts.reset)
        box = files.outbox(registry.get("scout"))
        box.mkdir(parents=True, exist_ok=True)
        (box / "brief.md").write_text("# Brief\n")
        (box / "notes.txt").write_text("x")
        got = posts.post("scout", "Read.", link={"title": "Brief", "file": "brief.md"})
        self.assertEqual(got["link"], {"title": "Brief", "file": "brief.md"})
        for bad in ("notes.txt", "gone.md", "../nova/brief.md"):
            self.assertNotIn("file", posts.post("scout", "x", link={"title": "t", "file": bad})["link"])
        self.assertNotIn("link", posts.post("nova", "x", link={"file": "brief.md"}), "not its outbox")


class QA(Case):
    def test_agent_only_sees_answers_after_done_and_can_only_change_its_own_card(self):
        from commandcenter import qa, server

        self.agent("researcher")
        self.agent("other")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        card = qa.open_("researcher", "Today", ["What should I do?"])
        qa.answer(card["id"], 1, "Still typing")
        handler = object.__new__(server.Handler)
        handler.client_address = ("127.0.0.1", 12345)
        handler.allowed = lambda: True
        handler.fail = lambda message, status: status
        handler.send_json = lambda value: value
        handler.path = f"/api/qa/{card['id']}"
        handler.headers = {"X-Platform-Agent": "other"}
        self.assertEqual(handler.do_GET(), 403)
        self.assertEqual(handler.qa_route(handler.path + "/update",
                                          {"agent": "researcher", "add": ["Next?"]}), 403)
        handler.headers = {"X-Platform-Agent": "researcher"}
        self.assertEqual(handler.do_GET()["questions"][0]["answer"], "")
        reply = handler.qa_route(handler.path + "/update", {"agent": "researcher", "add": ["Next?"]})
        self.assertEqual(reply["answered"], 0)
        self.assertEqual(reply["questions"][0]["answer"], "")
        handler.path = "/api/posts"
        self.assertEqual(handler.do_GET(), 403)
        handler.headers = {}
        self.assertEqual(handler.do_GET()["posts"][0]["qa"]["questions"][0]["answer"],
                         "Still typing")

    def test_an_answer_after_a_partial_log_row_survives_restart(self):
        from commandcenter import qa

        self.agent("researcher")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        card = qa.open_("researcher", "Today", ["Which version?"])
        with qa._file().open("a") as fh:
            fh.write('{"event":')
        qa.answer(card["id"], 1, "Second version")
        qa.reset()
        self.assertEqual(qa.get(card["id"])["questions"][0]["answer"], "Second version")

    def test_a_refused_clarification_does_not_leave_a_question_waiting(self):
        from unittest.mock import patch
        from commandcenter import broker, qa

        self.agent("researcher")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        card = qa.open_("researcher", "Today", ["Which version?"])
        qid = card["id"]
        with patch.object(broker, "send", side_effect=["held", False]):
            qa.ask(qid, 1, "What did you run?")
            qa.reply("researcher", qid, 1, "The new version.")
            with self.assertRaisesRegex(RuntimeError, "try again"):
                qa.ask(qid, 1, "What changed?")
        qa.reset()
        row = qa.get(qid)["questions"][0]
        self.assertEqual([msg["text"] for msg in row["thread"]],
                         ["What did you run?", "The new version."])
        self.assertFalse(row["asking"])

    def test_done_keeps_refused_and_newly_edited_answers_pending(self):
        from unittest.mock import patch
        from commandcenter import broker, qa

        self.agent("researcher")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        card = qa.open_("researcher", "Today", ["Which version?"])
        qid = card["id"]
        qa.answer(qid, 1, "First")
        with patch.object(broker, "send", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "try again"):
                qa.done(qid)
        self.assertEqual(qa.get(qid)["waiting"], [1])

        def accept(agent, text, wake):
            self.assertIn("His answer: First", text)
            qa.answer(qid, 1, "Second")
            return "held"

        with patch.object(broker, "send", side_effect=accept):
            qa.done(qid)
        qa.reset()
        row = qa.get(qid)["questions"][0]
        self.assertEqual((row["sent"], row["answer"]), ("First", "Second"))
        self.assertEqual(qa.get(qid)["waiting"], [1])

    def test_a_fast_agent_result_survives_the_answer_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from commandcenter import broker, qa

        self.agent("researcher")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        qid = qa.open_("researcher", "Today", ["Which version?"])["id"]
        qa.answer(qid, 1, "First")
        delivering = Event()
        reported = Event()

        def send(agent, text, wake):
            delivering.set()
            reported.wait(0.1)
            return "sent"

        def update():
            try:
                return qa.update("researcher", qid, [{"question": 1, "result": "Shipped", "tone": "done"}])
            finally:
                reported.set()

        with patch.object(broker, "send", side_effect=send), ThreadPoolExecutor(2) as pool:
            receipt = pool.submit(qa.done, qid)
            self.assertTrue(delivering.wait(2))
            result = pool.submit(update)
            receipt.result(timeout=2)
            result.result(timeout=2)

        qa.reset()
        card = qa.get(qid)
        row = card["questions"][0]
        self.assertEqual((row["sent"], row["result"], row["tone"]), ("First", "Shipped", "done"))
        self.assertEqual(card["state"], "open")

    def test_a_qa_is_one_live_post_answered_in_his_words_and_sent_on_done(self):
        """Keep all answers on one post until the owner submits them."""
        from unittest import mock
        from commandcenter import broker, qa
        self.agent("researcher")
        self.agent("other")
        self.addCleanup(posts.reset)
        self.addCleanup(qa.reset)
        sent = []
        self.enterContext(mock.patch.object(broker, "send", side_effect=lambda a, t, wake=False:
                                            sent.append((a, t)) or "sent"))
        seen = []
        posts.on_change(lambda event, payload: seen.append(payload["post"]))
        qa.on_change(lambda got: posts.resend(got["post"]))
        got = qa.open_("researcher", "Open for today", ["Close PR 1986?", "When is the build?"])
        post_id = got["post"]
        qa.answer(got["id"], 1, "close it")
        self.assertEqual(sent, [], "nothing reaches the agent before Done")
        qa.ask(got["id"], 2, "what is it exactly?")
        self.assertIn("what is it exactly?", sent[-1][1])
        qa.reply("researcher", got["id"], 2, "Sam's LPA in one doc.")
        with self.assertRaises(PermissionError):
            qa.reply("other", got["id"], 2, "not mine")
        qa.done(got["id"])
        self.assertIn("His answer: close it", sent[-1][1])
        self.assertNotIn("1.", sent[-1][1].split("Still unanswered")[1], "only 2 is still open")
        with self.assertRaises(PermissionError):
            qa.fill("researcher", got["id"], 2, "after the report", by_call=False)
        live = qa.update("researcher", got["id"], [{"question": 1, "result": "Closed #1986", "tone": "done"}])
        self.assertEqual(live["state"], "open")
        last = seen[-1]
        self.assertEqual(last["id"], post_id, "the same post again, never a new one")
        self.assertEqual(last["qa"]["questions"][0]["result"], "Closed #1986")
        self.assertEqual(last["qa"]["questions"][1]["thread"][-1]["who"], "agent")
        qa.reset()
        self.assertEqual(posts.listing()["posts"][0]["qa"]["questions"][0]["sent"], "close it",
                         "read back from the file")
