"""Quiet time: for a nap, nothing rings until it ends."""

from commandcenter import clock, inbox, phone, quiet
from tests import test_voice


class Quiet(test_voice.Routes):
    def test_a_nap_holds_calls_and_moves_alarms_to_the_end(self):
        self.addCleanup(quiet.reset)
        rec = self.agent("box")
        code, got = self.hit("POST", "/api/quiet", {"minutes": 60, "by": rec["id"]})
        self.assertEqual(code, 200)
        self.assertTrue(got["on"])
        self.assertEqual(self.hit("GET", "/api/state")[1]["quiet"], got["until"])
        code, _ = self.hit("POST", f"/api/agents/{rec['id']}/call", {"reason": "Wake up."})
        self.assertNotEqual(code, 200)
        inbox.add(rec["id"], "The flight moved.", urgency="urgent", judge=False)
        self.assertIsNone(inbox.ring_check())
        self.assertIsNone(inbox.ringing())
        soon = clock.now() + 600
        import datetime
        at = datetime.datetime.fromtimestamp(soon)
        alarm = phone.alarm(at.hour, at.minute, "gym")
        self.assertIn("quiet until", alarm["said"])
        self.assertTrue(any(c.get("kind") == "quiet" for c in phone.commands()["commands"]))
        quiet.set_for(0)
        self.assertFalse(quiet.on())
        self.assertEqual(inbox.ringing()["text"], "The flight moved.")

    def test_an_urgent_item_rings_once_however_long_the_rung_list_grew(self):
        """9 Nov 2026: past 200 rung ids, a new item could fall off the list and ring every 30 s."""
        rec = self.agent("box")
        held = inbox._pings()
        held["rung"] = [f"zz{i:03d}" for i in range(250)]
        inbox._save_pings(held)
        inbox.add(rec["id"], "The flight moved.", urgency="urgent", judge=False)
        inbox.ring_check()
        self.assertIsNotNone(inbox.ringing(), "it rang")
        clock.advance(31)
        self.assertIsNone(inbox.ring_check(), "rung once, not again")


    def test_a_task_ticked_in_quiet_time_takes_back_its_held_alarm(self):
        """9 Nov 2026: an alarm quiet time held past its own time still rang for a ticked task."""
        self.addCleanup(quiet.reset)
        from commandcenter import tasks
        import datetime
        phone.start()
        at = datetime.datetime.fromtimestamp(clock.now() + 600)
        alarm = phone.alarm(at.hour, at.minute, "gym")
        quiet.set_for(180)
        clock.freeze(clock.now() + 2 * 3600)
        tasks.tick(alarm["task"])
        sent = [c["alarm"] for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"]
        self.assertEqual(sent, [alarm["id"]])

    def test_a_held_alarm_covers_its_tasks_nag_when_quiet_ends(self):
        from datetime import datetime
        from unittest.mock import patch
        from commandcenter import nags, tasks

        self.addCleanup(quiet.reset)
        self.addCleanup(nags.reset)
        due = clock.now() + 600
        at = datetime.fromtimestamp(due)
        task = tasks.add_mine("Pick up the parcel", due=due, brief="Use set_alarm.")
        phone.alarm(at.hour, at.minute, task_id=task["id"])
        quiet.set_for(120)
        clock.freeze(quiet.until() + 1)

        with patch.object(nags, "_start_worker"):
            nags.check()
        self.assertTrue(nags._queue.empty())
        self.assertIn("alarm is the reminder", tasks.get(task["id"])["nag_log"][-1]["text"])

    def test_quiet_ended_early_brings_a_moved_alarm_back(self):
        """9 Nov 2026: an alarm moved to the end of quiet time still rang at the old end."""
        self.addCleanup(quiet.reset)
        import datetime
        quiet.set_for(120)
        at = datetime.datetime.fromtimestamp(clock.now() + 1800)
        alarm = phone.alarm(at.hour, at.minute, "gym")
        own = phone._due(at.hour, at.minute, clock.now())
        self.assertGreater(phone._alarms()[alarm["id"]]["due"], own)
        quiet.set_for(0)
        back = phone.open_alarms(alarm["task"])
        self.assertEqual([a["due"] for a in back], [own])

    def test_moving_a_task_preserves_the_original_offset_of_a_quiet_alarm(self):
        from datetime import datetime
        from commandcenter import tasks

        self.addCleanup(quiet.reset)
        phone.start()
        quiet.set_for(120)
        due = clock.now() + 30 * 60
        task = tasks.add_mine("Collect the parcel", due=due, brief="Use set_alarm.")
        alarm_at = datetime.fromtimestamp(due - 10 * 60)
        phone.alarm(alarm_at.hour, alarm_at.minute, task_id=task["id"])

        tasks.move(task["id"], due + 180 * 60)

        self.assertEqual([a["due"] for a in phone.open_alarms(task["id"])], [due + 170 * 60])

    def test_a_held_alarm_moves_with_a_longer_quiet_time(self):
        """9 Nov 2026: quiet made longer left a held alarm at the old end, so a tick sent no cancel."""
        self.addCleanup(quiet.reset)
        from commandcenter import tasks
        import datetime
        phone.start()
        at = datetime.datetime.fromtimestamp(clock.now() + 600)
        alarm = phone.alarm(at.hour, at.minute, "gym")
        quiet.set_for(60)
        clock.freeze(clock.now() + 1800)
        quiet.set_for(240)
        clock.freeze(clock.now() + 2 * 3600)
        tasks.tick(alarm["task"])
        sent = [c["alarm"] for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"]
        self.assertEqual(sent, [alarm["id"]])

    def test_quiet_ending_on_time_leaves_a_moved_alarm_booked(self):
        """9 Nov 2026: at the natural end of quiet, the daemon cancelled and rebooked moved alarms."""
        self.addCleanup(quiet.reset)
        import datetime
        clock.freeze(clock.now() // 60 * 60 + 17)
        quiet.set_for(120)
        end = quiet.until()
        at = datetime.datetime.fromtimestamp(clock.now() + 1800)
        alarm = phone.alarm(at.hour, at.minute, "gym")
        clock.freeze(end + 1)
        phone.quiet()
        sent = [c["alarm"] for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"]
        self.assertEqual(sent, [])
        self.assertIn(alarm["id"], [a["id"] for a in phone.open_alarms(alarm["task"])])
