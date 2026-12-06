"""WhatsApp triage: new messages only, Jev strictly above 0.9, the owning agent woken alone."""

import json

from commandcenter import config, memory, wa_triage, whatsapp
from tests.harness import Case


class Triage(Case):
    def setUp(self):
        super().setUp()
        self.agent("personal-assistant")
        self.told, self.asked = [], []
        from commandcenter import broker
        real_send, real_jev, real_key = broker.send, memory.post_jev, config.TYPESAFE_KEY
        broker.send = lambda agent, text, wake=True: self.told.append((agent, text, wake)) or "sent"
        self.scores = {}
        def jev(payload, key, timeout=None):
            self.asked.append(payload)
            out = {}
            for k, q in payload["questions"].items():
                words = q["instructions"]["message"]
                out[k] = {"noul": next((v for w, v in self.scores.items() if w in words), 0.1)}
            return {"answers": out}
        memory.post_jev = jev
        config.TYPESAFE_KEY = "test"
        self.addCleanup(setattr, broker, "send", real_send)
        self.addCleanup(setattr, memory, "post_jev", real_jev)
        self.addCleanup(setattr, config, "TYPESAFE_KEY", real_key)
        d = whatsapp._dir()
        (d / "messages").mkdir(parents=True, exist_ok=True)
        whatsapp._write_allowlist({"r@s.whatsapp.net": {"name": "Asha", "agent": "personal-assistant",
                                                        "side": "personal"}})
        self.file = d / "messages" / f"{whatsapp.safe_id('r@s.whatsapp.net')}.jsonl"

    def say(self, at, text, who="Asha"):
        with open(self.file, "a") as fh:
            fh.write(json.dumps({"at": at, "from": who, "text": text}) + "\n")

    def test_history_is_never_triaged_only_what_comes_after(self):
        self.say(100, "book the doctor for saturday")
        self.scores = {"doctor": 0.99}
        self.assertEqual(wa_triage.run_once(now=200), 0)
        self.assertEqual(self.asked, [], "a newly followed chat starts its bookmark now")
        self.say(300, "please pick up the cake at 6")
        self.scores = {"cake": 0.95}
        self.assertEqual(wa_triage.run_once(now=400), 1)
        agent, text, wake = self.told[0]
        self.assertEqual((agent, wake), ("personal-assistant", True))
        self.assertIn("pick up the cake", text)
        self.assertNotIn("doctor", text, "no neighbouring messages")
        self.assertEqual(wa_triage.run_once(now=500), 0, "never read again")

    def test_the_line_is_strictly_above_point_nine(self):
        wa_triage.run_once(now=10)
        self.say(20, "exactly ninety")
        self.say(21, "a joke")
        self.scores = {"exactly ninety": 0.9, "a joke": 0.2}
        self.assertEqual(wa_triage.run_once(now=30), 0)
        self.assertEqual(self.told, [])

    def test_a_failed_jev_leaves_the_messages_for_next_time(self):
        wa_triage.run_once(now=10)
        self.say(20, "send me the ppt by tonight")
        def broken(*a, **k):
            raise RuntimeError("TypeSafe could not be reached: timeout")
        memory.post_jev = broken
        self.assertEqual(wa_triage.run_once(now=30), 0)
        self.scores = {"ppt": 0.97}
        memory.post_jev = lambda payload, key, timeout=None: {"answers": {
            k: {"noul": 0.97} for k in payload["questions"]}}
        self.assertEqual(wa_triage.run_once(now=40), 1)
