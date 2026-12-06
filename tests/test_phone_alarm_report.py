"""An alarm that will not ring is said out loud: by a call to the owner, and to the agent that set it."""

from unittest.mock import Mock, patch

from commandcenter import clock, phone
from tests.harness import Case


class AlarmReport(Case):
    def setUp(self):
        super().setUp()
        self.said, self.told = [], []
        from commandcenter import broker, inbox
        real_add, real_tell = inbox.add, broker.send
        self.calls = []
        def add(agent, text, urgency="today", **kw):
            self.calls.append((agent, urgency))
            self.said.append(text)
            return {"id": "x"}
        inbox.add = add
        broker.send = lambda agent, text, wake=True: self.told.append((agent, text, wake)) or "held"
        self.addCleanup(setattr, inbox, "add", real_add)
        self.addCleanup(setattr, broker, "send", real_tell)
        self.agent("globex")
        self.work = Mock(spec=["Thread", "Timer"])
        self.enterContext(patch.object(phone, "threading", self.work))

    def run_alarm_check(self, command_id):
        self.work.Timer.assert_called_once()
        self.work.Timer.return_value.start.assert_called_once_with()
        timer = self.work.Timer.call_args
        delay, check = timer.args
        self.assertEqual(timer.kwargs["args"], (command_id,))
        clock.advance(delay)
        check(*timer.kwargs["args"])
        return delay

    def test_a_refused_alarm_is_reported_once_to_owner_and_the_agent(self):
        got = phone.alarm(15, 59, "Book the meeting room", by="globex")
        phone.done(got["id"], {"ok": False, "error": "The time 15:59 has already passed"})
        self.work.Thread.assert_called_once()
        self.work.Thread.return_value.start.assert_called_once_with()
        report = self.work.Thread.call_args.kwargs
        report["target"](*report["args"])
        self.assertEqual(len(self.said), 1)
        self.assertIn("15:59 alarm (Book the meeting room) will not ring", self.said[0])
        self.assertEqual(self.calls[0], ("globex", "urgent"), "a call, in the name of the agent that set it")
        self.assertEqual(self.told[0][0], "globex")
        self.assertFalse(self.told[0][2], "the agent is not woken for it")
        phone._report(dict(phone._load()[-1]), "again")
        self.assertEqual(len(self.said), 1, "said once")

    def test_an_alarm_still_waiting_near_its_time_is_reported(self):
        due = phone._due(7, 30, clock.now())
        got = phone.alarm(7, 30, "Gym", by="globex")
        self.run_alarm_check(got["id"])
        self.assertEqual(due - clock.now(), phone.CHECK_BEFORE)
        self.assertIn("has not reached your phone", self.said[0])

    def test_a_taken_alarm_is_not_reported(self):
        got = phone.alarm(7, 30, "Gym", by="globex")
        phone.done(got["id"], {"ok": True})
        self.run_alarm_check(got["id"])
        self.assertEqual(self.said, [])

    def test_an_alarm_queued_while_ergo_is_not_connected_is_reported_early(self):
        phone.on_listening(lambda: False)
        got = phone.alarm(23, 59, "Gym", by="globex")
        self.assertIn("not connected", got["said"])
        self.assertEqual(self.run_alarm_check(got["id"]), phone.DEAF_CHECK)
        self.assertIn("Ergo on your phone is not connected", self.said[0])
