"""Nags: a late task keeps coming back until it is done. A nag run is
born for it with the owner's brief and the log so far, and a next nag is always left behind."""

import threading
from unittest.mock import patch

from commandcenter import broker, clock, cron, fresh, nags, tasks
from tests.harness import Case
from tests.test_inbox import local


class Nags(Case):
    def test_concurrent_nag_checks_queue_one_run_for_a_task(self):
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 19, 16, 30))
        task = tasks.add_mine("Check the notice", by="assistant", due=clock.now() - 60)
        entered, resume = threading.Event(), threading.Event()
        push = nags._push

        def delayed(task, when):
            if not entered.is_set():
                entered.set()
                resume.wait(2)
            push(task, when)

        with (patch.object(nags, "_push", side_effect=delayed),
              patch.object(nags, "_start_worker"), patch.object(nags, "arm")):
            first = threading.Thread(target=nags.check)
            first.start()
            try:
                self.assertTrue(entered.wait(2))
                nags.check()
            finally:
                resume.set()
                first.join(2)
        self.assertFalse(first.is_alive())
        self.assertEqual(nags._queue.get_nowait(), task["id"])
        self.assertTrue(nags._queue.empty())

    def test_ending_quiet_early_releases_a_due_nag(self):
        from commandcenter import inbox, phone, quiet

        self.agent("assistant")
        self.addCleanup(nags.reset)
        self.addCleanup(quiet.reset)
        task = tasks.add_mine("Check the letter", by="assistant", due=clock.now() - 60)
        with (patch.object(nags, "_start_worker"), patch.object(phone, "quiet"),
              patch.object(inbox, "ring_check")):
            quiet.set_for(60)
            self.assertTrue(nags._queue.empty())
            self.assertEqual(nags.arm(), 3601)
            clock.advance(600)
            quiet.set_for(0)
            self.assertEqual(nags._queue.get_nowait(), task["id"])

    def test_a_nag_that_logs_its_result_does_not_log_it_twice_when_full(self):
        self.agent("assistant")
        self.addCleanup(nags.reset)
        task = tasks.add_mine("Book the tickets", by="assistant", due=clock.now() - 60)
        for i in range(tasks.NAG_LOG):
            tasks.set_nag(task["id"], "assistant", note=f"earlier note {i}")

        def run_and_log(*args):
            tasks.set_nag(task["id"], "assistant", note="sent notification")
            return {"reply": "Sent notification\ntask succeeded"}

        with patch.object(fresh, "run", side_effect=run_and_log), patch.object(cron, "_show"):
            nags.run(task["id"])

        notes = [row["text"] for row in tasks.get(task["id"])["nag_log"]]
        self.assertEqual(notes[-2:], [f"earlier note {tasks.NAG_LOG - 1}", "sent notification"])

    def test_a_late_task_gets_a_run_with_its_story_and_always_a_next_nag(self):
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 19, 16, 30))
        self.addCleanup(clock.unfreeze)
        real_worker = nags._start_worker
        nags._start_worker = lambda: None
        self.addCleanup(setattr, nags, "_start_worker", real_worker)
        seen = []
        real_run, real_leave, real_show = fresh.run, broker.leave, cron._show
        fresh.run = lambda job, prompt, timeout: (seen.append((job, prompt)) or
                                                  {"reply": "Called him\ntask succeeded"})
        broker.leave = lambda agent, text: None
        cron._show = lambda *a: None
        self.addCleanup(setattr, fresh, "run", real_run)
        self.addCleanup(setattr, broker, "leave", real_leave)
        self.addCleanup(setattr, cron, "_show", real_show)

        task = tasks.add_mine("Get the printouts", by="assistant", due=clock.now() - 1800,
                              brief="Needed before 22:00. Call him first.")
        tasks.set_nag(task["id"], "assistant", note="15:30 brief left")
        nags.check()
        nags._queue.get_nowait()
        nags.run(task["id"])

        job, prompt = seen[0]
        self.assertEqual((job["agent"], job["model"]), ("assistant", "haiku"))
        self.assertIn("Needed before 22:00. Call him first.", prompt)
        self.assertIn("15:30 brief left", prompt, "the run reads what the last one did")
        after = tasks.get(task["id"])
        self.assertEqual(after["nag_log"][-1]["text"], "Called him",
                         "a run that logged nothing still leaves its line")
        self.assertGreater(after["nag_at"], clock.now(), "and a next nag, set before it ran")

        tasks.tick(task["id"])
        self.assertIsNone(nags.due_at(tasks.get(task["id"])), "a ticked task nags no more")

    def test_a_task_moved_while_its_run_waits_is_not_nagged(self):
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 19, 19, 46))
        self.addCleanup(clock.unfreeze)
        real_run = fresh.run
        fresh.run = lambda *a: self.fail("a run for a task that is not due")
        self.addCleanup(setattr, fresh, "run", real_run)
        task = tasks.add_mine("Fix the notice date", by="assistant", due=clock.now() - 60)
        tasks.move(task["id"], clock.now() + 30, actor="assistant")
        self.assertIsNone(nags.run(task["id"]))
        self.assertIsNone(tasks.get(task["id"])["nag_at"], "the move's time stands")

    def test_a_run_queued_before_the_night_does_not_start_in_it(self):
        """9 Nov 2026: queued at 23:20, a run could start after 23:30 and ring him."""
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 19, 23, 20))
        self.addCleanup(clock.unfreeze)
        real_worker, real_run = nags._start_worker, fresh.run
        nags._start_worker = lambda: None
        fresh.run = lambda *a: self.fail("a run in the night window")
        self.addCleanup(setattr, nags, "_start_worker", real_worker)
        self.addCleanup(setattr, fresh, "run", real_run)
        task = tasks.add_mine("Pack the bag", by="assistant", due=clock.now() - 600)
        nags.check()
        nags._queue.get_nowait()
        clock.freeze(local(2026, 10, 19, 23, 35))
        self.assertIsNone(nags.run(task["id"]))
        self.assertEqual(tasks.get(task["id"])["nag_at"], nags.by_day(clock.now()))

    def test_an_urgent_brief_nags_every_five_minutes_with_no_limit_of_its_own(self):
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 20, 21, 55))
        self.addCleanup(clock.unfreeze)
        real_worker = nags._start_worker
        nags._start_worker = lambda: None
        self.addCleanup(setattr, nags, "_start_worker", real_worker)
        brief = "Urgent: a call every 5 minutes, no limit, until he ticks it or says stop."
        task = tasks.add_mine("Feed Asha's cats", by="assistant", due=clock.now() - 300,
                              brief=brief)
        seen = []

        def nag_run(job, prompt, timeout):
            seen.append(prompt)
            tasks.set_nag(task["id"], "assistant", note="call 3", next_in_minutes=5)
            return {"reply": "Called him\ntask succeeded"}
        real_run, real_leave, real_show = fresh.run, broker.leave, cron._show
        fresh.run, broker.leave, cron._show = nag_run, (lambda a, t: None), (lambda *a: None)
        self.addCleanup(setattr, fresh, "run", real_run)
        self.addCleanup(setattr, broker, "leave", real_leave)
        self.addCleanup(setattr, cron, "_show", real_show)

        nags.check()
        nags.run(nags._queue.get_nowait())
        self.assertIn(brief, seen[0])
        self.assertNotIn("two calls", seen[0], "the house cap is for a task with no brief")
        self.assertEqual(tasks.get(task["id"])["nag_at"], clock.now() + 300,
                         "the brief's five minutes stand, not the hour set before the run")

    def test_a_time_he_asked_for_rings_in_the_night_and_a_moved_nag_is_told(self):
        # 20 Oct 2026: he asked the assistant for a call at 23:45, and the night window moved it to
        # 08:00 without a word.
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 20, 23, 45))
        self.addCleanup(clock.unfreeze)
        real_worker, real_leave = nags._start_worker, broker.leave
        nags._start_worker = lambda: None
        told = []
        broker.leave = lambda agent, text: told.append((agent, text))
        self.addCleanup(setattr, nags, "_start_worker", real_worker)
        self.addCleanup(setattr, broker, "leave", real_leave)

        asked = tasks.add_mine("Clean up your bag", by="assistant", due=clock.now() - 10,
                               night_ok=True)
        chosen = tasks.add_mine("Pay the gym", by="assistant", due=clock.now() - 10)
        self.assertIsNone(asked["nag_waits_until"])
        self.assertEqual(chosen["nag_waits_until"], local(2026, 10, 21, 8, 0))

        nags.check()
        self.assertEqual(nags._queue.get_nowait(), asked["id"], "his own time rings at night")
        self.assertTrue(nags._queue.empty())
        self.assertEqual(tasks.get(chosen["id"])["nag_at"], local(2026, 10, 21, 8, 0))
        self.assertEqual(len(told), 1)
        self.assertEqual(told[0][0], "assistant")
        self.assertIn("because of the night window", told[0][1])


class AlarmCovers(Case):
    def test_an_alarm_at_the_due_time_is_the_first_nag_but_a_nag_runs_own_alarm_is_not(self):
        """28 Oct 2026: an alarm at 11:10, then the nag run's own at 11:12."""
        from commandcenter import phone
        self.agent("assistant")
        self.addCleanup(nags.reset)
        clock.freeze(local(2026, 10, 28, 11, 0))
        self.addCleanup(clock.unfreeze)
        real_worker = nags._start_worker
        nags._start_worker = lambda: None
        self.addCleanup(setattr, nags, "_start_worker", real_worker)
        task = tasks.add_mine("Set up the Mac", by="assistant", due=local(2026, 10, 28, 11, 10), brief="Use set_alarm.")
        phone.alarm(11, 10, task_id=task["id"], by="assistant")
        clock.freeze(local(2026, 10, 28, 11, 10) + 1)
        nags.check()
        self.assertTrue(nags._queue.empty(), "the alarm is the reminder")
        self.assertIn("11:10 alarm", tasks.get(task["id"])["nag_log"][-1]["text"])
        clock.freeze(local(2026, 10, 28, 11, 11))
        phone.alarm(11, 13, task_id=task["id"], by="assistant")    # as a nag run would
        clock.freeze(local(2026, 10, 28, 11, 11) + 30)
        tasks.set_nag(task["id"], "assistant", note="alarm", next_at=clock.now() + 60)
        clock.freeze(local(2026, 10, 28, 11, 13))
        nags.check()
        self.assertFalse(nags._queue.empty(), "a nag run's own alarm does not stop the next nag")


class Worker(Case):
    def test_a_nag_queued_as_the_worker_stops_still_runs(self):
        import queue, threading
        self.addCleanup(nags.reset)
        ran = threading.Event()
        real_run, real_queue = nags.run, nags._queue
        nags.run = lambda task_id: ran.set()
        self.addCleanup(setattr, nags, "run", real_run)

        class Late(queue.Queue):
            first = True

            def get(self, *a, **kw):
                if self.first:
                    # The worker's wait ran out, and a nag comes in before it stops.
                    self.first = False
                    self.put("t1")
                    nags._start_worker()
                    raise queue.Empty
                return super().get(*a, **kw)

        nags._queue = Late()
        self.addCleanup(setattr, nags, "_queue", real_queue)
        nags._start_worker()
        self.assertTrue(ran.wait(3), "the nag waited for the next task event")


class MovedQuietTask(Case):
    def test_a_quiet_task_that_used_its_notifications_notifies_again_once_moved(self):
        """9 Nov 2026: a moved quiet task kept its spent count and never notified again."""
        from commandcenter import reminders, tasks
        owner = self.agent("assistant")
        task = tasks.add_mine("Call the bank", by=owner["id"], due=clock.now(), brief="Quiet.")
        for _ in range(2):
            self.assertTrue(reminders.send(owner["id"], "Call the bank", task["id"])["ok"])
        self.assertIsNone(nags.due_at(tasks.get(task["id"])), "both notifications used")
        tasks.move(task["id"], clock.now() + 86400)
        self.assertIsNotNone(nags.due_at(tasks.get(task["id"])), "a new day, new notifications")
