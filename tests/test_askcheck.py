"""The ask check: Jev flags a line of a finished turn that holds an ask
of the owner on no list, and a fresh run of the same agent gets it. A line is flagged once."""

from unittest import mock

from commandcenter import askcheck, clock, config, cron, memory, phone, registry, tasks
from tests.harness import Case

TURN = """Evening check done: two meetings read.
- Reporting deadlines view in FundOS. The owner said "I'll note it". Neither has a date.
- Boardwalk told Mohit and Lee to come back in May."""


class Check(Case):
    def test_a_missed_ask_goes_to_a_fix_run_once(self):
        self.agent("vera")
        jev = {"answers": {"l0": {"noul": 0.02}, "l1": {"noul": 0.85}, "l2": {"noul": 0.02}}}
        with mock.patch.object(config, "TYPESAFE_KEY", "k"), \
                mock.patch.object(memory, "post_jev", return_value=jev):
            first = askcheck.check("vera", TURN)
            again = askcheck.check("vera", TURN)
        self.assertEqual([line for line, _ in first], [askcheck.lines_of(TURN)[1]])
        self.assertEqual(again, [], "a line is flagged once")
        fix = [j for j in cron.all() if j.get("reason") == askcheck.REASON]
        self.assertEqual(len(fix), 1)
        self.assertIn("Reporting deadlines view", fix[0]["task"])
        self.assertEqual(fix[0]["kind"], "fresh")

    def test_a_reply_on_a_call_is_not_checked(self):
        self.agent("assistant")
        with mock.patch.object(askcheck, "enabled", return_value=True), \
                mock.patch.object(askcheck.threading, "Thread") as thread:
            askcheck.turn_done("assistant", TURN, prompt="[you are on a call from Researcher, over a cord]\n\nTeams?")
            thread.assert_not_called()
            askcheck.turn_done("assistant", TURN, prompt="what is on my list today")
            thread.assert_called_once()

    def test_the_ask_check_only_gets_active_alarms_from_its_house(self):
        personal = self.agent("box")
        folder = self.dir / "ergo-work" / "check"
        folder.mkdir(parents=True)
        work = registry.create(name="check", cwd=str(folder))
        when = clock.now() + 600
        alarms = {"one": {"due": when, "by": personal["id"], "label": "personal alarm"},
                  "two": {"due": when, "by": work["id"], "label": "work alarm"},
                  "three": {"due": when, "by": personal["id"], "label": "cancelled", "cancelled": True},
                  "four": {"due": when, "by": personal["id"], "task": "work-task", "label": "work task"}}
        with (mock.patch.object(phone, "_alarms", return_value=alarms),
              mock.patch.object(tasks, "get", return_value={"side": "work"})):
            own = askcheck.his_list(personal["id"], "personal")
            other = askcheck.his_list(work["id"], "work")
        self.assertEqual([row["title"] for row in own], ["personal alarm", "work alarm"])
        self.assertEqual([row["title"] for row in other], ["work task"])

    def test_failed_scheduling_does_not_consume_an_ask(self):
        self.agent("retry")
        jev = {"answers": {"l1": {"noul": 0.9}}}
        with mock.patch.object(memory, "post_jev", return_value=jev):
            with mock.patch.object(cron, "add", side_effect=OSError("test write failed")):
                self.assertEqual(askcheck.check("retry", TURN), [])
            self.assertEqual([line for line, _ in askcheck.check("retry", TURN)],
                             [askcheck.lines_of(TURN)[1]])
            self.assertEqual(askcheck.check("retry", TURN), [])
