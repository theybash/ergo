"""The focus nudge: the phone asks after minutes on a watched app; this side says whether to nudge."""

from unittest.mock import patch

from commandcenter import calm, clock, focus, reads, server
from tests import test_voice


class Focus(test_voice.Routes):
    def test_focus_settings_are_only_read_from_the_console(self):
        focus.save({"look": "B"})
        self.assertEqual(self.hit("GET", "/api/focus")[0], 403)
        with patch.object(server.Handler, "from_console", return_value=True):
            code, rules = self.hit("GET", "/api/focus")
        self.assertEqual(code, 200)
        self.assertEqual(rules["look"], "B")


    def test_it_nudges_for_an_unread_reply_and_holds_in_calm_mode(self):
        rec = self.agent("box")
        reads.mark(rec["id"])
        said = {"last_message": "Done with the Desktop tab.\nNext line.", "last_message_at": "2999-01-01T00:00:00Z"}
        orig = server.newest_said
        server.newest_said = lambda *a: said
        self.addCleanup(setattr, server, "newest_said", orig)
        focus.sent(rec["id"])
        self.addCleanup(focus.reset)
        code, got = self.hit("POST", "/api/phone/focus/ask")
        self.assertEqual(focus.ask(include_preview=True)["reply_preview"], "Done with the Desktop tab…")
        self.assertEqual(code, 200)
        self.assertTrue(got["nudge"])
        self.assertEqual(got["agent_id"], rec["id"])
        self.assertIn("replied", got["why"])
        self.assertNotIn("reply_preview", got)
        self.assertIn("com.instagram.android", got["apps"])
        calm.save({"on": True})
        self.addCleanup(calm.save, {"on": False})
        self.assertFalse(focus.ask()["nudge"])
        self.assertEqual(self.hit("POST", "/api/phone/focus/event", {"what": "tapped"})[0], 200)
        self.assertEqual(self.hit("POST", "/api/phone/focus/event", {"what": "instagram"})[0], 400)


    def test_phone_digest_syncs_watch_rules_without_collecting_app_names(self):
        focus.save({"look": "B", "minutes": 4, "apps": ["example.app"]})
        self.assertEqual(server.phone_digest({})["focus"],
                         {"look": "B", "minutes": 5, "apps": ["example.app"], "at_office": False})

    def test_his_own_message_nudges_anywhere_for_thirty_minutes(self):
        focus.reset()
        self.addCleanup(focus.reset)
        rec = self.agent("box")
        self.assertFalse(focus.ask()["nudge"])
        with patch.object(server.Handler, "from_console", return_value=True), \
                patch("commandcenter.broker.send", return_value="held"):
            self.assertEqual(self.hit("POST", f"/api/agents/{rec['id']}/message", {"text": "fix it"})[0], 200)
        got = focus.ask()
        self.assertTrue(got["nudge"] and got["at_office"])
        self.assertEqual((got["agent_id"], got["why"]), (rec["id"], "box is on it."))
        self.assertTrue(server.phone_digest({})["focus"]["at_office"])
        later = clock.now() + focus.WAIT + 1
        with patch.object(clock, "now", return_value=later):
            self.assertFalse(focus.ask()["nudge"])
