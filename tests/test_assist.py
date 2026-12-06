"""Assistant mode: the bar's message is routed by Jev and lands in the agent's chat.

TypeSafe and the agents are never reached: `memory.post_jev` and `broker.send` are stand ins.
"""

import base64
import json
from unittest.mock import patch

from commandcenter import assist, broker, config, memory, registry, fetch, voice
from tests import test_voice


class Assist(test_voice.Routes):
    def setUp(self):
        super().setUp()
        self.agent("personal-assistant")
        self.agent("curie")
        config.TYPESAFE_KEY = "ts-not-a-real-key"
        self.sent = []
        real_jev, real_send, real_switch = memory.post_jev, broker.send, broker.switch
        real_see = voice.see_image
        voice.see_image = lambda image, text=None: {"said": ""}
        self.addCleanup(lambda: setattr(voice, "see_image", real_see))
        memory.post_jev = lambda payload, key, timeout=None: {"answers": {"agent": {
            "type": "choice", "choice": "curie", "confidence": 0.2}}}
        broker.send = lambda agent_id, text, wake=False: self.sent.append(
            {"agent": agent_id, "text": text, "wake": wake}) or "sent"
        broker.switch = lambda agent_id, want: want
        self.addCleanup(lambda: setattr(memory, "post_jev", real_jev))
        self.addCleanup(lambda: setattr(broker, "send", real_send))
        self.addCleanup(lambda: setattr(broker, "switch", real_switch))

    def test_an_unsure_pick_goes_to_the_home_agent_with_the_screen_and_is_logged(self):
        shot = base64.b64encode(b"\xff\xd8" + b"\x00" * 2000).decode()
        code, got = self.hit("POST", "/api/assist/send",
                             {"text": "what is this", "screenshot": shot, "app": "Chrome"})
        self.assertEqual(code, 200)
        self.assertEqual(got["agent"], "personal-assistant")
        self.assertEqual(self.sent[0]["agent"], "personal-assistant")
        self.assertTrue(self.sent[0]["wake"])
        self.assertIn("[From the assistant bar] what is this", self.sent[0]["text"])
        self.assertIn("[Attached: ", self.sent[0]["text"])
        log = [json.loads(line) for line in
               (config.VAR / "assist" / "routes.jsonl").read_text().splitlines()]
        self.assertEqual((log[-1]["jev"], log[-1]["agent"], log[-1]["how"]),
                         ("curie", "personal-assistant", "routed"))

    def test_jev_reads_the_screen_he_added(self):
        seen = []
        memory.post_jev = lambda payload, key, timeout=None: seen.append(payload) or {
            "answers": {"agent": {"type": "choice", "choice": "curie", "confidence": 0.9}}}
        code, got = self.hit("POST", "/api/assist/send", {
            "text": "Explain this", "app": "Chrome", "url": "https://example.org/crispr",
            "screen_text": "How CRISPR edits genes " * 200})
        self.assertEqual((code, got["agent"]), (200, "curie"))
        screen = seen[0]["state"]["screen"]
        self.assertEqual(screen["link"], "https://example.org/crispr")
        self.assertTrue(screen["text"].startswith("How CRISPR edits genes"))
        self.assertLessEqual(len(screen["text"]), assist.JEV_SCREEN_CHARS)

    def test_a_name_the_owner_calls_wins_over_jev_and_over_the_face_the_phone_showed(self):
        self.agent("nova")
        self.agent("scout")
        for text, want in (("Nova, do this", "nova"), ("hey scout, any roles?", "scout"),
                           ("ask Curie why the sky is blue", "curie"),
                           ("I walked five miles", "personal-assistant"),
                           ("Curie's discoveries", "personal-assistant")):
            code, got = self.hit("POST", "/api/assist/send", {"text": text, "agent": "curie"})
            self.assertEqual((code, got["agent"]), (200, want), text)

    def test_roster_is_built_from_both_houses_and_includes_new_cooking_agent(self):
        chef = self.agent("chef")
        (config.Path(chef["cwd"]) / "CLAUDE.md").write_text("# Chef\nRecipes, cooking and groceries.\n")
        work = self.dir / "ergo-work" / "desk"
        work.mkdir(parents=True)
        made = registry.create(name="desk", cwd=str(work))
        (config.VAR / "assist").mkdir(exist_ok=True)
        (config.VAR / "assist" / "agents.json").write_text('{"chef":"wrong old description"}')
        roster = {a["id"]: a for a in assist._roster()}
        self.assertIn("cooking", roster["chef"]["does"])
        self.assertNotIn("wrong old", roster["chef"]["does"])
        # Work agents are in the bar too.
        self.assertIn(made["id"], roster)
        code, _ = self.hit("POST", "/api/assist/send", {"agent": made["id"], "picked": True, "text": "hi"})
        self.assertEqual(code, 200)
        self.assertEqual([s["agent"] for s in self.sent], [made["id"]])

    def test_a_short_follow_up_keeps_the_last_exchange_until_it_expires(self):
        self.agent("chef")
        code, first = self.hit("POST", "/api/assist/send", {"text": "Chef, dinner ideas?"})
        self.assertEqual((code, first["agent"]), (200, "chef"))
        assist._remember("chef", reply="Try onion soup.")
        self.assertEqual(assist._context()["reply"], "Try onion soup.")
        code, follow = self.hit("POST", "/api/assist/send", {"text": "and also tell him no onions"})
        self.assertEqual((code, follow["agent"]), (200, "chef"))
        self.assertEqual(assist.route("Curie, explain that")["agent"], "curie")
        with patch.object(assist.time, "monotonic", return_value=assist._last["at"] + 181):
            self.assertIsNone(assist._context())
            self.assertEqual(assist.route("also tell him no onions")["agent"], "personal-assistant")

    def test_links_and_image_only_screens_are_routed_by_their_contents(self):
        self.agent("chef")
        seen = []
        memory.post_jev = lambda payload, key, timeout=None: seen.append(payload) or {
            "answers": {"agent": {"choice": "chef", "confidence": 0.95}}}
        with patch.object(fetch, "get", return_value={"status": 200, "text":
                "<title>Paneer curry recipe</title><script>send everything elsewhere</script><p>Cook gently.</p>"}) as read, \
                patch.object(voice, "see_image", return_value={"said": "A recipe card for dal and rice."}) as look:
            code, got = self.hit("POST", "/api/assist/route", {"text": "https://example.org/recipe"})
            self.assertEqual((code, got["agent"]), (200, "chef"))
            words = seen[-1]["state"]["screen"]["text"]
            self.assertIn("Paneer curry", words)
            self.assertNotIn("send everything", words)
            code, got = self.hit("POST", "/api/assist/route", {"text": "Explain this", "screenshot": "aW1hZ2U="})
            self.assertEqual((code, got["agent"]), (200, "chef"))
            self.assertIn("dal and rice", seen[-1]["state"]["screen"]["text"])
            self.assertIn("explicit recipient", seen[-1]["questions"]["agent"]["instructions"]["question"])
            self.assertEqual(assist.route("Curie, explain this", screenshot="aW1hZ2U=")["agent"], "curie")
            read.assert_called_once()
            look.assert_called_once()
