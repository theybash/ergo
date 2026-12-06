"""Email drafts: an agent drafts, the owner's tap sends after a minute's undo."""

import io
import json
import os
import time
from unittest.mock import patch

from commandcenter import config, files, mail, registry, server
from tests.harness import Case


class Mail(Case):
    def test_mail_uses_the_configured_token_file_with_the_previous_path_as_default(self):
        key = "PLATFORM_MAIL_TOKEN_FILE"
        with patch.dict(os.environ):
            os.environ.pop(key, None)
            self.assertEqual(str(config.mail_token_file()),
                             str(config.VAR / "mail" / "gmail-token.json"))
        token_file = self.dir / "mail-token.json"
        token_file.write_text(json.dumps({
            "client_id": "fixture-id", "client_secret": "fixture-secret",
            "refresh_token": "fixture-refresh", "token_uri": "https://mail.example.invalid/token",
        }))
        with (patch.dict(os.environ, {key: str(token_file)}),
              patch.dict(mail._access, {"token": None, "until": 0}),
              patch.object(mail.urllib.request, "urlopen",
                           return_value=io.BytesIO(b'{"access_token":"fixture-access"}')) as refresh):
            self.assertEqual(mail._token(), "fixture-access")
        self.assertEqual(refresh.call_args.args[0].full_url, "https://mail.example.invalid/token")

    def test_two_drafts_in_the_same_millisecond_can_be_edited_separately(self):
        self.agent("scout")
        with patch.object(mail.time, "time", return_value=1234):
            first = mail.draft("scout", "hr@example.com", "First", "First.")
            second = mail.draft("scout", "hr@example.com", "Second", "Second.")
        self.assertNotEqual(first["id"], second["id"])
        mail.update(second["id"], {"subject": "Edited"}, by="scout", agent_id="scout")
        self.assertEqual([row["subject"] for row in mail.mine("scout")["drafts"]],
                         ["First", "Edited"])

    def test_console_reads_all_drafts_and_an_agent_reads_its_own(self):
        rec = self.agent("scout")
        item = mail.draft(rec["id"], "hr@example.com", "Application", "Hello.")
        handler = object.__new__(server.Handler)
        handler.headers = {"X-Platform-Agent": rec["id"]}
        handler.path = "/api/mail/drafts"
        handler.allowed = lambda: True
        handler.fail = lambda message, status: status
        handler.send_json = lambda value: value
        with patch.object(server.Handler, "from_console", return_value=True) as console:
            self.assertEqual(handler.do_GET(), 403)
            console.return_value = False
            self.assertEqual(handler.mail_route("mine", {})["drafts"][0]["id"], item["id"])
            console.return_value = True
            handler.headers = {}
            self.assertEqual(handler.do_GET()["drafts"][0]["id"], item["id"])

    def test_a_draft_stays_with_its_agent_after_a_folder_move(self):
        agent = self.agent("scout")
        other = self.agent("editor")
        draft = mail.draft(agent["id"], "hr@example.com", "Application", "Hello.")
        folder = self.dir / "moved"
        folder.mkdir()
        registry.update(agent["id"], cwd=str(folder))
        self.assertEqual([row["id"] for row in mail.mine(agent["id"])["drafts"]], [draft["id"]])
        with self.assertRaises(PermissionError):
            mail.discard(draft["id"], agent_id=other["id"])

    def test_a_draft_waits_for_the_tap_then_goes_once(self):
        self.addCleanup(mail.reset)
        rec = self.agent("scout")
        box = files.outbox(rec)
        box.mkdir(parents=True, exist_ok=True)
        (box / "cv.pdf").write_bytes(b"%PDF-1.4")
        sent = []
        real = mail._send
        mail._send = lambda row: sent.append(row) or {"id": "g1"}
        self.addCleanup(setattr, mail, "_send", real)
        d = mail.draft("scout", "hr@example.com", "Application", "Hello.", attach=["cv.pdf"],
                       send_at="2030-01-02 09:30")
        self.assertEqual((d["state"], d["attach"]), ("draft", ["cv.pdf"]))
        with self.assertRaises(ValueError):
            mail.draft("scout", "not an address", "x", "y")

        queued = mail.schedule(d["id"], None, {"subject": "Application, the owner"})
        self.assertGreaterEqual(queued["send_at"], time.time() + mail.UNDO_SECONDS - 2, "a minute to undo")
        self.assertEqual(mail.cancel(d["id"])["state"], "draft", "undo")
        mail.schedule(d["id"])
        rows = mail._rows()
        rows[0]["send_at"] = time.time() - 1
        mail._save(rows)
        mail._fire(d["id"])
        mail._fire(d["id"])
        self.assertEqual(len(sent), 1, "once")
        self.assertEqual(sent[0]["subject"], "Application, the owner", "as edited")
        self.assertEqual(mail._rows(), [], "gone once sent")
        self.addCleanup(setattr, mail, "FROM", mail.FROM)
        mail.FROM = "owner@example.com"
        msg = mail._message(dict(sent[0], body="Hello."))
        self.assertEqual(msg["From"], mail.FROM)
        self.assertEqual([p.get_filename() for p in msg.iter_attachments()], ["cv.pdf"])

    def test_his_edits_are_saved_and_the_agent_edits_or_discards_only_its_own(self):
        self.addCleanup(mail.reset)
        self.agent("scout")
        self.agent("assistant")
        d = mail.draft("scout", "hr@example.com", "Application", "Hello.")
        mail.update(d["id"], {"subject": "Application, the owner Joshi"}, by="owner")
        mine = mail.mine("scout")["drafts"][0]
        self.assertEqual(mine["subject"], "Application, the owner Joshi", "his edit is kept")
        self.assertEqual(mine["original"]["subject"], "Application", "and the agent's first version")
        self.assertEqual(mine["edits"][-1]["by"], "owner")
        mail.update(d["id"], {"body": "Hello again."}, by="scout", agent_id="scout")
        self.assertEqual([r["body"] for r in mail._rows()], ["Hello again."], "in place, no new card")
        with self.assertRaises(PermissionError):
            mail.discard(d["id"], agent_id="assistant")
        mail.discard(d["id"], agent_id="scout")
        self.assertEqual(mail._rows(), [])


    def test_an_agent_edit_never_overwrites_his_newer_words(self):
        self.addCleanup(mail.reset)
        self.agent("scout")
        d = mail.draft("scout", "hr@example.com", "Application", "Hello.")
        mail.update(d["id"], {"body": "Hi Ana."}, by="owner")
        with self.assertRaises(ValueError):
            mail.update(d["id"], {"body": "Hello, team."}, by="scout", agent_id="scout")
        self.assertEqual(mail._rows()[0]["body"], "Hi Ana.", "his words stay")
        rev = mail.mine("scout")["drafts"][0]["rev"]
        mail.update(d["id"], {"body": "Hi Ana, thanks.", "rev": rev}, by="scout", agent_id="scout")
        self.assertEqual(mail._rows()[0]["body"], "Hi Ana, thanks.", "read again, then it goes in")

    def test_edit_without_a_revision_cannot_overwrite_a_rolled_out_console_edit(self):
        self.agent("scout")
        item = mail.draft("scout", "hr@example.com", "Application", "Hello.")
        mail.update(item["id"], {"body": "His words"})
        for i in range(mail.KEEP_EDITS):
            mail.update(item["id"], {"subject": f"Subject {i}"}, by="scout")
        with self.assertRaisesRegex(ValueError, "read it again"):
            mail.update(item["id"], {"body": "Overwrite"}, by="scout", agent_id="scout")
        self.assertEqual(mail.mine("scout")["drafts"][0]["body"], "His words")

    def test_his_change_after_the_agents_read_refuses_that_field_even_after_its_own_edit(self):
        self.addCleanup(mail.reset)
        self.agent("scout")
        d = mail.draft("scout", "hr@example.com", "Application", "A")
        read = mail.mine("scout")["drafts"][0].get("rev") or 0
        mail.update(d["id"], {"body": "B"}, by="owner")
        row = mail.update(d["id"], {"subject": "Hi", "rev": read}, by="scout", agent_id="scout")
        with self.assertRaises(ValueError):
            mail.update(d["id"], {"body": "A, longer", "rev": read}, by="scout", agent_id="scout")
        with self.assertRaises(ValueError):
            mail.update(d["id"], {"body": "A, longer"}, by="scout", agent_id="scout")
        self.assertEqual(mail._rows()[0]["body"], "B", "his words stay")
        mail.update(d["id"], {"subject": "Hi again", "rev": row["rev"]}, by="scout", agent_id="scout")
        self.assertEqual(mail._rows()[0]["subject"], "Hi again", "its own new rev works twice")


class Body(Case):
    def test_a_wrapped_body_goes_out_as_html_and_text_with_whole_paragraphs(self):
        """His rule: a text-only body wrapped at 78 characters reads as a narrow column on his phone."""
        from commandcenter import mail
        body = ("Thanks for the call today. I went through the numbers you sent and they look\n"
                "right to me, with one question about the second quarter.\n\nBest,\nthe owner")
        msg = mail._message({"agent": "assistant", "to": ["ana@example.com"], "subject": "Numbers",
                             "body": body})
        self.assertEqual(msg.get_content_type(), "multipart/alternative")
        plain = msg.get_body(("plain",)).get_content()
        markup = msg.get_body(("html",)).get_content()
        self.assertIn("they look right to me", plain)
        self.assertIn("<p>Thanks for the call today. I went through the numbers you sent and they "
                      "look right to me, with one question about the second quarter.</p>", markup)
        self.assertIn("<p>Best,<br>the owner</p>", markup)


class AttachLink(Case):
    def test_message_rechecks_attachment_size_when_the_file_has_changed(self):
        rec = self.agent("scout")
        box = files.outbox(rec)
        box.mkdir(parents=True)
        first = box / "first.txt"
        first.write_bytes(b"123")
        (box / "second.txt").write_bytes(b"456")

        with patch.object(mail, "MAX_ATTACH", 7):
            draft = mail.draft("scout", "hr@example.com", "Draft", "Hello.",
                               attach=["first.txt", "second.txt"])
            self.assertEqual(len(list(mail._message(draft).iter_attachments())), 2)
            first.write_bytes(b"12345")
            with self.assertRaisesRegex(ValueError, "attachments are over"):
                mail._message(draft)

    def test_a_link_in_the_outbox_to_a_file_outside_it_is_not_attached(self):
        """9 Nov 2026: is_file() followed a link, so a credentials file could be attached."""
        from commandcenter import mail
        rec = self.agent("assistant")
        box = files.outbox(rec)
        box.mkdir(parents=True, exist_ok=True)
        secret = self.dir / "secret.txt"
        secret.write_text("token")
        (box / "notes.txt").symlink_to(secret)
        (box / "real.txt").write_text("fine")
        self.assertEqual(mail._attachments(rec, ["real.txt"])[0], "real.txt")
        with self.assertRaisesRegex(ValueError, "outside your outbox"):
            mail._attachments(rec, ["notes.txt"])
        copy = box.with_name("borrowed")
        box.rename(copy)
        box.symlink_to(copy, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "outside your outbox"):
            mail.draft(rec["id"], "test@example.com", "Draft", "Hello.", attach=["real.txt"])
