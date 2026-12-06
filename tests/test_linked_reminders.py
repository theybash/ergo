"""A task's alarm and reminder job follow it: a move shifts them, a tick stops them (the owner's top
complaint about reminders, 5 November 2026)."""

from commandcenter import clock, cron, phone, tasks
from tests.harness import Case


class LinkedReminders(Case):
    def test_restart_applies_a_task_close_that_did_not_reach_its_jobs(self):
        self.agent("pa")
        task = tasks.add_mine("Pay the rent", due=clock.now() + 3600)
        once = cron.add("pa", "Remind him about rent", in_minutes=30, task_id=task["id"])
        daily = cron.add("pa", "Check rent again", at="09:00", task_id=task["id"])
        tasks.tick(task["id"])
        cron.reset()
        tasks.reset()

        cron.recover_closed_tasks()
        self.assertIsNone(cron.get(once["id"]))
        self.assertFalse(cron.get(daily["id"])["enabled"])

    def test_alarm_and_job_follow_a_moved_task_and_stop_when_it_is_ticked(self):
        self.agent("pa")
        tasks.on_change(phone.on_task)
        tasks.on_change(cron.on_task)
        due = clock.now() + 3 * 3600
        task = tasks.add_mine("Pay the rent", due=due, brief="Use set_alarm.")
        alarm = phone.alarm(*self.hm(due - 600), task_id=task["id"], by="pa")
        job = cron.add("pa", "Remind him about the rent", once=due - 1800,
                       task_id=task["id"])

        tasks.move(task["id"], due + 7200)
        alarms = [a for a in phone._alarms().values() if a.get("task") == task["id"]]
        live = [a for a in alarms if not a.get("cancelled")]
        self.assertTrue(phone._alarms()[alarm["id"]]["cancelled"], "the old alarm is taken back")
        self.assertEqual(len(live), 1)
        self.assertAlmostEqual(live[0]["due"], due + 7200 - 600, delta=60,
                               msg="ten minutes before the new time, as before the old one")
        self.assertAlmostEqual(cron.get(job["id"])["once"], due + 7200 - 1800, delta=1)

        far = tasks.move(task["id"], due + 3 * 86400)
        held = [a for a in phone._alarms().values() if a.get("later") and not a.get("cancelled")]
        self.assertEqual(len(held), 1, "an alarm days away waits on the laptop")
        self.assertAlmostEqual(held[0]["due"], far["due"] - 600, delta=60)

        tasks.tick(task["id"])
        self.assertIsNone(cron.get(job["id"]), "a ticked task takes its one-off job away")
        self.assertFalse([a for a in phone._alarms().values()
                          if a.get("task") == task["id"] and phone._open(a, clock.now())])

    @staticmethod
    def hm(at):
        import datetime
        t = datetime.datetime.fromtimestamp(at)
        return t.hour, t.minute
