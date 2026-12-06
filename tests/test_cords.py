"""Cords: what happens to one after it finishes.

A cord is drawn on the console while it runs. Once it is over it belongs to the log, not the screen,
and the operator found a failed call still drawn twenty minutes later.
"""

import threading
import time
from unittest.mock import patch

from commandcenter import cords
from tests.harness import Case


class Finishing(Case):
    def test_a_finished_call_leaves_the_list(self):
        """Transfers always did this and calls never did."""
        cord = {"id": "abc123", "kind": "call", "from": "one", "to": "two",
                "instruction": "ask", "state": "running", "budget": 4, "used": 1,
                "summary": None, "created": time.time(), "messages": []}
        with cords._lock:
            cords._cords[cord["id"]] = cord
        cords._forget_soon(cord["id"], after=0.05)
        for _ in range(60):
            if not cords.get("abc123"):
                break
            time.sleep(0.05)
        self.assertIsNone(cords.get("abc123"))

    def test_it_is_gone_from_the_list_the_console_reads(self):
        with cords._lock:
            cords._cords["keep"] = {"id": "keep", "kind": "call", "from": "a", "to": "b",
                                    "state": "running", "created": time.time(), "messages": []}
        self.assertEqual([c["id"] for c in cords.all()], ["keep"])
        cords._forget_soon("keep", after=0.05)
        for _ in range(60):
            if not cords.all():
                break
            time.sleep(0.05)
        self.assertEqual(cords.all(), [])

    def test_forgetting_one_that_has_already_gone_is_harmless(self):
        cords._forget_soon("never-existed", after=0.05)
        time.sleep(0.3)
        self.assertEqual(cords.all(), [])

    def test_a_cord_needs_two_different_agents(self):
        self.agent("box")
        with self.assertRaises(ValueError):
            cords.transfer("box", "box", "do a thing")

    def test_a_cord_to_an_agent_that_does_not_exist(self):
        self.agent("box")
        with self.assertRaises(KeyError):
            cords.transfer("box", "nobody", "do a thing")

    def test_both_ends_must_be_awake(self):
        """Waking one here would hide a decision the operator should make: waking costs memory."""
        self.agent("one")
        self.agent("two")
        with self.assertRaises(RuntimeError):
            cords.transfer("one", "two", "do a thing")


    def test_a_transfer_to_a_busy_agent_is_held_not_failed(self):
        """A held transfer still arrives later, so "failed" made the sender resend it."""
        self.agent("one")
        self.agent("two")
        real = (cords.broker.awake, cords.broker.send, cords.transcript.last_message)
        cords.broker.awake = lambda agent: True
        woke = []
        cords.broker.send = lambda agent, text, wake=False: woke.append(wake) or "held"
        cords.transcript.last_message = lambda rec: "the plan"
        try:
            cord = cords.transfer("one", "two", "use this")
        finally:
            cords.broker.awake, cords.broker.send, cords.transcript.last_message = real
        self.assertEqual(cord["state"], "held")
        # Only an urgent hold goes in when the receiver's turn ends.
        self.assertEqual(woke, [True])


class Budget(Case):
    def test_a_hangup_on_the_last_message_completes_the_call(self):
        """Seventeen calls at budget 2 or 3 timed out, though the caller hung up or never could."""
        self.agent("one")
        self.agent("two")
        said = iter(["What is the plan?", "The plan is X.", "Thanks.\nHANGUP: the plan is X."])
        real_ask, real_awake = cords.ask, cords.broker.awake
        cords.ask = lambda agent, prompt, **kw: next(said)
        cords.broker.awake = lambda agent: True
        try:
            cord = cords.call("one", "two", "ask", budget=2)
            for _ in range(60):
                if cords.get(cord["id"])["state"] != "running":
                    break
                time.sleep(0.05)
        finally:
            cords.ask, cords.broker.awake = real_ask, real_awake
        done = cords.get(cord["id"])
        self.assertEqual((done["state"], done["summary"]), ("completed", "the plan is X."))


    def test_the_stop_button_ends_the_call_while_the_callee_answers(self):
        """9 Nov 2026: a stopped call ran on, and its own thread finished it again as failed."""
        self.agent("one")
        self.agent("two")
        asked, answering = [], threading.Event()

        def ask(agent, prompt, **kw):
            asked.append(agent)
            if agent == "two":
                answering.set()
                time.sleep(0.3)
                return "The plan is X."
            return "What is the plan?"
        real_ask, real_awake = cords.ask, cords.broker.awake
        cords.ask, cords.broker.awake = ask, lambda agent: True
        try:
            cord = cords.call("one", "two", "ask", budget=6)
            answering.wait(2)
            self.assertTrue(cords.hangup(cord["id"], "stopped by the owner"))
            time.sleep(0.6)
        finally:
            cords.ask, cords.broker.awake = real_ask, real_awake
        done = cords.get(cord["id"])
        self.assertEqual((done["state"], done["summary"]), ("completed", "stopped by the owner"))
        self.assertEqual(asked, ["one", "two"], "nobody is asked anything after the stop")


    def test_a_question_from_a_job_never_goes_through_the_callers_chat(self):
        """12 Nov 2026: a job's call opened in the day chat, and the job never heard the answer."""
        self.agent("one")
        self.agent("two")
        asked = []

        def ask(agent, prompt, **kw):
            asked.append(agent)
            return "The plan is X."
        real_ask, real_awake = cords.ask, cords.broker.awake
        cords.ask, cords.broker.awake = ask, lambda agent: True
        try:
            done = cords.question("one", "two", "what is the plan?", job="j1")
        finally:
            cords.ask, cords.broker.awake = real_ask, real_awake
        self.assertEqual((done["state"], done["summary"]), ("completed", "The plan is X."))
        self.assertEqual(asked, ["two"], "only the callee is asked")


class WaitClock:
    def __init__(self):
        self.now = 0
        self.events = []

    def time(self):
        return self.now

    def at(self, after, action):
        self.events.append((self.now + after, action))

    def sleep(self, seconds):
        self.now += seconds
        due = [action for at, action in self.events if at <= self.now]
        self.events = [(at, action) for at, action in self.events if at > self.now]
        for action in due:
            action()


class Waiting(Case):
    def setUp(self):
        super().setUp()
        self.wait_clock = WaitClock()
        self.enterContext(patch.object(cords, "time", self.wait_clock))

    def test_an_agent_still_working_gets_past_the_timeout(self):
        """On 8 Oct Creator answered a call after ten minutes of work, and the call had failed at five."""
        rec = self.agent("two")
        clock = self.wait_clock

        class Engine:
            def working(self):
                return clock.time() < 2.5

        def send(agent, text, wake=False):
            self.wait_clock.at(2.0, lambda: self.transcript_for(rec, [
                self.said(text, "user"), self.said("the answer")]))
            return "sent"

        real = cords.broker.send, cords.broker.awake, cords.broker.get
        cords.broker.send, cords.broker.awake = send, lambda agent: True
        cords.broker.get = lambda agent: Engine()
        try:
            reply = cords.ask("two", "a question", timeout=1.0, working_limit=10.0)
        finally:
            cords.broker.send, cords.broker.awake, cords.broker.get = real
        self.assertEqual(reply, "the answer")

    def test_a_busy_caller_is_waited_for_not_failed(self):
        """On 5 Nov Research called Ada from inside its own turn; the opening was held and the
        call failed at once. The call now waits for the held opening to go in."""
        rec = self.agent("one")
        first = [self.said("call Ada", "user"), self.said("placing the call")]

        def send(agent, text, wake=False):
            cords.mailbox.hold(agent, text, urgent=True)

            def turn_ends():
                self.transcript_for(rec, first)
                cords.mailbox.take(agent)

            self.wait_clock.at(1.0, turn_ends)
            self.wait_clock.at(2.0, lambda: self.transcript_for(rec, first + [
                self.said(text, "user"), self.said("the opening")]))
            return "held"

        real = cords.broker.send, cords.broker.awake, cords.broker.get
        cords.broker.send, cords.broker.awake = send, lambda agent: True
        cords.broker.get = lambda agent: None
        try:
            reply = cords.ask("one", "open the call", timeout=15.0, whole=True)
        finally:
            cords.broker.send, cords.broker.awake, cords.broker.get = real
            cords.mailbox.reset()
        self.assertEqual(reply, "the opening")

    def test_a_timed_out_job_withdraws_only_its_undelivered_prompt(self):
        self.agent("one")
        cords.mailbox.hold("one", "other work", urgent=True)

        def send(agent, text, wake=False):
            cords.mailbox.hold(agent, text, urgent=True)
            return "held"

        with patch.object(cords.broker, "send", send), patch.object(cords.broker, "awake", return_value=True):
            self.assertIsNone(cords.ask("one", "this job attempt", timeout=1, cancel_held=True))
        self.assertEqual([row["text"] for row in cords.mailbox.peek("one")], ["other work"])

    def test_the_end_of_a_busy_turn_is_not_the_answer(self):
        """A job sent to a busy agent waited in its queue, and the end of the turn already running
        came back as the job's result. The reply now starts after the message's own line."""
        rec = self.agent("one")
        first = [self.said("fix the build", "user"), self.said("working on it")]
        self.transcript_for(rec, first)

        def send(agent, text, wake=False):
            # The running turn ends first, then the queued message goes in and is answered.
            self.wait_clock.at(1.0, lambda: self.transcript_for(rec, first + [
                self.said("the build is fixed")]))
            self.wait_clock.at(3.0, lambda: self.transcript_for(rec, first + [
                self.said("the build is fixed"), self.said(text, "user"),
                self.said("the job result")]))
            return "sent"

        real = cords.broker.send, cords.broker.awake, cords.broker.get
        cords.broker.send, cords.broker.awake = send, lambda agent: True
        cords.broker.get = lambda agent: None
        try:
            reply = cords.ask("one", "run the job", timeout=15.0)
        finally:
            cords.broker.send, cords.broker.awake, cords.broker.get = real
        self.assertEqual(reply, "the job result")
