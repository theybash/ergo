"""The phone as a place the fleet can reach: alarms it sets and notifications it keeps."""

import json

from commandcenter import clock, config, phone, voice
from tests import test_voice


class Phone(test_voice.Routes):
    def test_startup_cancels_an_alarm_for_a_task_closed_before_shutdown(self):
        from unittest.mock import patch
        from commandcenter import tasks

        task = tasks.add_mine("Collect the parcel", brief="Use set_alarm.")
        with patch.object(phone, "_arm_check"):
            alarm = phone.alarm(18, 0, task_id=task["id"])
            tasks.tick(task["id"])
            self.assertTrue(phone.open_alarms(task["id"]))
            phone.start()

        self.assertEqual(phone.open_alarms(task["id"]), [])
        commands = phone.commands()["commands"]
        self.assertEqual([(row["kind"], row.get("alarm")) for row in commands],
                         [("cancel_alarm", alarm["id"])])

    def test_alarm_cancellation_replaces_legacy_state_and_its_command_together(self):
        from unittest.mock import patch

        alarm_id = "old-alarm"
        now = clock.now()
        phone._commands_file().write_text(json.dumps([
            {"id": alarm_id, "kind": "alarm", "hour": 18, "minute": 0, "at": now, "state": "waiting"}
        ]))
        phone._alarms_file().write_text(json.dumps({
            alarm_id: {"id": alarm_id, "hour": 18, "minute": 0, "due": now + 3600}
        }))

        with patch.object(phone.storage, "write_text", wraps=phone.storage.write_text) as save:
            phone.cancel(alarm_id)
        self.assertEqual(save.call_count, 1)
        state = json.loads(phone._state_file().read_text())
        self.assertTrue(state["alarms"][alarm_id]["cancelled"])
        self.assertEqual(state["commands"][0]["state"], "cancelled")
        self.assertEqual(state["commands"][1]["alarm"], alarm_id)
        self.assertNotIn(alarm_id, [row["id"] for row in phone.commands()["commands"]])

    def test_cancel_with_a_held_alarm_id_cancels_its_phone_booking(self):
        from unittest.mock import patch
        from commandcenter import reminders, tasks

        owner = self.agent("alarm-owner")
        due = int(clock.now() // 60) * 60 + 3 * 86400
        task = tasks.add_mine("Visit", by=owner["id"], due=due, brief="Use set_alarm")
        with patch.object(phone, "_arm_later"), patch.object(phone, "_arm_check"):
            held = reminders.task_alarm(task["id"], "alarm", due)["id"]
            clock.freeze(due - phone.LATER_LEAD)
            booked = phone._book_later(held)
            self.assertNotEqual(booked, held)
            result = reminders.task_alarm(task["id"], "alarm_remove", alarm_id=held)
        self.assertEqual(result["cancelled"], [booked])
        self.assertIn(booked, [command.get("alarm") for command in phone.commands()["commands"]])

    def test_console_task_alarm_move_cancels_old_and_keeps_date(self):
        from unittest.mock import patch
        from commandcenter import reminders, server, tasks
        owner = self.agent("alarm-owner")
        task = tasks.add_mine("Visit", by=owner["id"], due=clock.now(), brief="Use set_alarm")
        other = tasks.add_mine("Other", by=owner["id"], due=clock.now(), brief="Use set_alarm")
        path = "/api/tasks/" + task["id"]
        due = int((clock.now() + 7200) // 60) * 60
        for action in ("alarm", "alarm_move", "alarm_remove"):
            self.assertEqual(self.hit("POST", path + "/" + action, {"due": due})[0], 403)
        with patch.object(server.Handler, "from_console", return_value=True), patch.object(phone, "_arm_check"), patch.object(phone, "_arm_later"), patch("commandcenter.broker.send"):
            first = self.hit("POST", path + "/alarm", {"due": due})[1]["id"]
            self.assertEqual(phone._alarms()[first]["due"], due)
            self.assertEqual(self.hit("POST", path + "/alarm_move", {"alarm_id": first, "due": 0})[0], 400)
            self.assertFalse(phone._alarms()[first].get("cancelled"))
            self.assertEqual(self.hit("POST", "/api/tasks/" + other["id"] + "/alarm_remove", {"alarm_id": first})[0], 400)
            code, moved = self.hit("POST", path + "/alarm_move", {"alarm_id": first, "due": due + 3600})
            self.assertEqual(code, 200)
            second = moved["id"]
            commands = phone.commands()["commands"]
            self.assertNotIn(first, [c["id"] for c in commands])
            self.assertIn(first, [c.get("alarm") for c in commands if c["kind"] == "cancel_alarm"])
            self.assertIn(second, [c["id"] for c in commands if c["kind"] == "alarm"])
            self.assertEqual(phone._alarms()[second]["due"], due + 3600)
            later_due = due + 3 * 86400
            later = self.hit("POST", path + "/alarm_move", {"alarm_id": second, "due": later_due})[1]["id"]
            self.assertTrue(phone._alarms()[later]["later"])
            self.assertEqual(phone._alarms()[later]["due"], later_due)
            self.assertNotIn(later, [c["id"] for c in phone.commands()["commands"]])
            with patch.object(clock, "now", return_value=later_due - 1800):
                booked = phone._book_later(later)
                self.assertEqual(phone._alarms()[booked]["due"], later_due)
                visible = phone.alarm_listing()["items"]
                self.assertNotIn(later, [a["id"] for a in visible])
                self.assertEqual(self.hit("POST", path + "/alarm_remove", {"alarm_id": booked})[0], 200)
                self.assertIn(booked, [c.get("alarm") for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"])
            reminders.set_mode(task["id"], "off")
            self.assertEqual(self.hit("POST", path + "/alarm", {"due": due})[0], 400)
            reminders.set_mode(task["id"], "ring")
            tasks.tick(task["id"])
            self.assertEqual(self.hit("POST", path + "/alarm", {"due": due})[0], 400)

    def test_console_reminder_modes_override_briefs_and_cancel_delivery(self):
        from unittest.mock import patch
        from commandcenter import inbox, nags, reminders, server, tasks
        owner = self.agent("assistant")
        task = tasks.add_mine("Mode test", by=owner["id"], due=clock.now(), brief="Use set_alarm.")
        path = "/api/tasks/" + task["id"] + "/reminder"
        self.assertEqual(reminders.mode(task), "ring")
        self.assertEqual(reminders.mode({"brief": "Use set_alarm", "alarms_off": True}), "note")
        self.assertEqual(reminders.mode({}), "note")
        self.assertEqual(self.hit("POST", path, {"mode": "off"})[0], 403)
        self.assertEqual(self.hit("GET", "/api/tasks/reminders")[0], 403)
        with patch.object(phone, "_arm_check"), patch.object(server.Handler, "from_console", return_value=True), patch("commandcenter.broker.send") as told:
            booked = phone.alarm(12, 0, "Mode test", owner["id"], task["id"])
            before = self.hit("GET", "/api/tasks/reminders")[1]["tasks"][task["id"]]
            self.assertEqual(before["next"], phone._alarms()[booked["id"]]["due"])
            self.assertEqual(self.hit("POST", path, {"mode": "invalid"})[0], 400)
            self.assertEqual(self.hit("POST", path, {"mode": "note"})[0], 200)
            self.assertTrue(phone._alarms()[booked["id"]]["cancelled"])
            self.hit("POST", path, {"mode": "note"})
            self.assertEqual(told.call_count, 1)
            self.assertIn("the owner set Mode test to Notify", told.call_args.args[1])
            tasks.set_nag(task["id"], owner["id"], brief="Use set_alarm. Notify with no limit.", alarms_off=False)
            with self.assertRaises(ValueError):
                phone.alarm(13, 0, "Mode test", owner["id"], task["id"])
            first = reminders.send(owner["id"], "One", task["id"])
            self.assertEqual(reminders.summaries()[task["id"]]["next"], clock.now())
            reminders.acknowledge(first["id"], "posted")
            reminders.send(owner["id"], "Two", task["id"])
            self.assertTrue(reminders.send(owner["id"], "Three", task["id"])["capped"])
            self.assertEqual(reminders.summaries()[task["id"]]["sent"], 1)
            self.hit("POST", path, {"mode": "off"})
            tasks.set_nag(task["id"], owner["id"], off=False, alarms_off=False)
            self.assertIsNone(nags.due_at(tasks.get(task["id"])))
            with self.assertRaisesRegex(ValueError, "Silent"):
                reminders.send(owner["id"], "Silent must not send", task["id"])
            self.assertEqual(inbox.get(first["id"])["status"], "closed")
            self.assertIsNone(reminders.summaries()[task["id"]]["next"])
            tasks.reset()
            self.assertEqual(tasks.get(task["id"])["reminder_mode"], "off")
            self.hit("POST", path, {"mode": "ring"})
            self.assertEqual(reminders.mode(tasks.get(task["id"])), "ring")
            self.assertIsNotNone(nags.due_at(tasks.get(task["id"])))
            phone.alarm(13, 0, "Allowed again", owner["id"], task["id"])
            self.assertIn("Reminder mode: ring", nags.prompt(tasks.get(task["id"]), "Ada"))
            self.assertEqual(told.call_count, 3)
            tasks.tick(task["id"])
            self.assertEqual(self.hit("POST", path, {"mode": "note"})[0], 400)

    def test_notification_route_cap_receipt_and_task_lifetime(self):
        from unittest.mock import patch
        from commandcenter import inbox, nags, reminders, server, tasks, tools
        owner = self.agent("note-owner")
        other = self.agent("other-owner")
        task = tasks.add_mine("Pick up glasses", by=owner["id"], due=clock.now())
        tasks.set_nag(task["id"], owner["id"], brief="Notify twice, 60 minutes apart.")
        tasks.on_change(phone.on_task)
        body = {"by": owner["id"], "task_id": task["id"], "text": "Your glasses are ready."}
        self.assertIn("notify_owner", tools.REACHES_OWNER)
        with patch.object(tools, "ME", owner["id"]), patch.object(tools, "call") as call:
            tools.notify_owner(body["text"], task["id"])
            call.assert_called_once_with("/api/phone/note", "POST", body)
        self.assertEqual(self.hit("POST", "/api/phone/note", dict(body, by=other["id"]))[0], 400)
        code, first = self.hit("POST", "/api/phone/note", body)
        self.assertEqual(code, 200)
        self.assertEqual(inbox.get(first["id"])["kind"], "note")
        self.assertIsNone(inbox.get(first["id"])["expires"])
        self.assertNotIn(first["id"], [i["id"] for i in inbox.for_call()])
        with patch.object(inbox, "_ping") as ping:
            self.assertIsNone(inbox.tick())
            ping.assert_not_called()
        self.assertEqual(phone.commands()["commands"], [])
        ack = "/api/phone/note/" + first["id"]
        self.assertEqual(self.hit("POST", ack + "/dismissed")[0], 403)
        with patch.object(server.Handler, "from_console", return_value=True):
            self.assertEqual(self.hit("POST", ack + "/posted")[0], 200)
            self.assertEqual(phone.alarm_listing()["items"][0]["state"], "posted")
            self.hit("POST", ack + "/dismissed")
        second = self.hit("POST", "/api/phone/note", body)[1]
        tasks.reset()
        tasks.on_change(phone.on_task)
        self.assertTrue(self.hit("POST", "/api/phone/note", body)[1]["capped"])
        self.assertIsNone(nags.due_at(tasks.get(task["id"])))
        tasks.set_nag(task["id"], owner["id"], brief="Send 3 notifications, 60 minutes apart.")
        self.assertEqual(reminders.policy(tasks.get(task["id"])), (3, 2))
        third = self.hit("POST", "/api/phone/note", body)[1]
        self.assertTrue(third["ok"])
        tasks.tick(task["id"])
        self.assertTrue(all(inbox.get(i["id"])["status"] == "closed" for i in (first, second, third)))
        self.assertEqual(self.hit("POST", "/api/phone/note", body)[0], 400)
        dropped = tasks.add_mine("A quiet task", by=owner["id"], due=clock.now())
        note = reminders.send(owner["id"], "A quiet reminder", dropped["id"])
        tasks.dismiss(dropped["id"])
        self.assertEqual(inbox.get(note["id"])["status"], "closed")
        self.assertEqual(reminders.policy({"brief": "notify until done"}), (None, 0))
        self.assertEqual(reminders.policy({"brief": "Ring alarms daily, no limit.", "notification_count": 2}), (2, 2))
        daily = dict(task, brief="2 notifications per day", notification_day=clock.local().strftime('%Y-%m-%d'), notification_day_count=2)
        self.assertGreater(nags.due_at(daily), clock.now())

    def test_console_alarm_list_and_turn_off_task_alarms(self):
        from unittest.mock import patch
        from commandcenter import server, tasks
        owner = self.agent("reminder-owner")
        task = tasks.add_mine("Buy glasses", by=owner["id"], due=clock.now() + 3600, brief="Use set_alarm.")
        with patch.object(phone, "_arm_check"):
            alarm = phone.alarm(12, 0, "Glasses", owner["id"], task["id"])
        self.assertEqual(self.hit("GET", "/api/phone/alarms")[0], 403)
        self.assertEqual(self.hit("POST", "/api/phone/alarms/quiet-task", {"task_id": task["id"]})[0], 403)
        with patch.object(server.Handler, "from_console", return_value=True):
            code, got = self.hit("GET", "/api/phone/alarms")
            self.assertEqual(code, 200)
            self.assertEqual((got["items"][0]["state"], got["items"][0]["title"]), ("upcoming", "Buy glasses"))
            with patch("commandcenter.broker.send") as sent:
                code, got = self.hit("POST", "/api/phone/alarms/quiet-task", {"task_id": task["id"]})
                self.assertEqual((code, got["cancelled"]), (200, [alarm["id"]]))
                self.assertEqual(sent.call_args.args[0], owner["id"])
            self.assertEqual(self.hit("GET", "/api/phone/alarms")[1]["items"][0]["state"], "cancelled")
        self.assertTrue(tasks.get(task["id"])["alarms_off"])
        self.assertEqual(tasks.get(task["id"])["reminder_mode"], "note")
        with self.assertRaisesRegex(ValueError, "turned alarms off"):
            phone.alarm(13, 0, "Glasses", owner["id"], task["id"])

    def test_an_alarm_is_queued_fetched_and_done(self):
        code, got = self.hit("POST", "/api/phone/alarm", {"hour": 6, "minute": 30, "label": "gym"})
        self.assertEqual(code, 200)
        self.assertIn("06:30", got["said"])
        code, listed = self.hit("GET", "/api/phone/commands")
        self.assertEqual([c["id"] for c in listed["commands"]], [got["id"]])
        self.assertEqual(listed["commands"][0]["label"], "gym")
        code, _ = self.hit("POST", f"/api/phone/commands/{got['id']}/done", {"ok": True})
        self.assertEqual(code, 200)
        self.assertEqual(self.hit("GET", "/api/phone/commands")[1]["commands"], [])
        self.assertEqual(phone.last_command(got["id"])["state"], "done")

    def test_a_held_alarm_is_not_handed_out_and_is_done_later(self):
        got = phone.alarm(15, 25, "call")
        self.hit("POST", f"/api/phone/commands/{got['id']}/done", {"ok": True, "held": True})
        self.assertEqual(phone.last_command(got["id"])["state"], "held")
        self.assertEqual(phone.commands()["commands"], [])
        self.hit("POST", f"/api/phone/commands/{got['id']}/done", {"ok": True})
        self.assertEqual(phone.last_command(got["id"])["state"], "done")

    def test_a_late_held_ack_does_not_undo_a_finished_alarm(self):
        got = phone.alarm(15, 25, "call")
        path = f"/api/phone/commands/{got['id']}/done"
        self.hit("POST", path, {"ok": True})
        done = phone.last_command(got["id"])
        clock.advance(1)
        self.assertEqual(self.hit("POST", path, {"ok": True, "held": True})[0], 200)
        self.assertEqual(phone.last_command(got["id"]), done)

    def test_a_meeting_alarm_rings_its_label_with_no_task(self):
        from commandcenter import tasks
        before = len(tasks._read(tasks._log_file()))
        code, got = self.hit("POST", "/api/phone/alarm", {"hour": 16, "minute": 20,
                                                         "label": "Call with Sam",
                                                         "no_task": True})
        self.assertEqual((code, got["task"]), (200, ""))
        self.assertEqual(phone.commands()["commands"][0]["label"], "Call with Sam")
        self.assertEqual(len(tasks._read(tasks._log_file())), before)

    def test_a_bad_time_is_refused(self):
        for body in ({"hour": 24, "minute": 0}, {"hour": 7, "minute": 60}, {"hour": "x"}):
            code, _ = self.hit("POST", "/api/phone/alarm", body)
            self.assertEqual(code, 400)
        self.assertEqual(phone.commands()["commands"], [])

    def test_a_stale_alarm_is_never_handed_out(self):
        phone.alarm(7, 0)
        clock.freeze(clock.now() + phone.COMMAND_TTL + 1)
        self.assertEqual(phone.commands()["commands"], [])

    def test_desk_can_set_an_alarm(self):
        said = voice.call("set_alarm", {"hour": 21, "minute": 5, "label": "call mom"})
        self.assertTrue(said["ok"])
        self.assertEqual(phone.commands()["commands"][0]["hour"], 21)
        self.assertIn("set_alarm", [t["name"] for t in voice.TOOLS])

    def test_notifications_are_kept_once_each(self):
        from unittest.mock import patch
        from commandcenter import server

        batch = {"items": [
            {"key": "wa|1", "package": "com.whatsapp", "app": "WhatsApp", "title": "Ankur",
             "text": "  are you coming   tonight? ", "posted": 1000},
            {"key": "gm|2", "package": "com.google.android.gm", "app": "Gmail", "title": "",
             "text": "", "posted": 1001},
        ]}
        code, got = self.hit("POST", "/api/phone/notifications", batch)
        self.assertEqual(code, 200)
        self.assertEqual(got["kept"], 1, "a notification with no title or text is not kept")
        code, again = self.hit("POST", "/api/phone/notifications", batch)
        self.assertEqual(again["kept"], 0, "a resent batch is not written twice")
        lines = (config.PHONE_DIR / "notifications.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["text"], "are you coming tonight?")
        path = "/api/phone/notifications?n=5"
        self.assertEqual(self.hit("GET", path)[0], 403)
        with patch.object(server.Handler, "from_console", return_value=True):
            self.assertEqual(self.hit("GET", path)[1]["items"][0]["app"], "WhatsApp")

    def test_a_restart_still_knows_what_it_kept(self):
        item = {"key": "wa|9", "package": "com.whatsapp", "title": "A", "text": "hi", "posted": 5}
        phone.keep({"items": [item]})
        phone.reset()
        self.assertEqual(phone.keep({"items": [item]})["kept"], 0)

    def test_notification_retry_keeps_only_rows_missing_from_a_partial_append(self):
        from unittest.mock import patch
        from commandcenter import logs

        items = {"items": [
            {"key": "one", "title": "First", "posted": 1},
            {"key": "two", "title": "Second", "posted": 2},
        ]}
        append_row = logs.append_row

        def partial(path, rows):
            rows = rows.splitlines()
            append_row(path, rows[0])
            with path.open("a") as fh:
                fh.write(rows[1][:12])
            raise OSError("disk is full")

        with patch.object(logs, "append_row", side_effect=partial):
            with self.assertRaises(OSError):
                phone.keep(items)
        self.assertEqual(phone.keep(items)["kept"], 1)
        self.assertEqual([row["title"] for row in phone.recent()["items"]], ["First", "Second"])

    def test_notifications_must_be_a_list(self):
        code, _ = self.hit("POST", "/api/phone/notifications", {"items": "nope"})
        self.assertEqual(code, 400)

    def test_concurrent_phone_token_writes_leave_one_complete_private_token(self):
        from concurrent.futures import ThreadPoolExecutor
        from commandcenter import fcm

        tokens = ["tok:" + str(i).zfill(40) for i in range(24)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertTrue(all(result["ok"] for result in pool.map(fcm.save_token, tokens)))
        self.assertIn(fcm.token(), tokens)
        self.assertEqual(fcm._token_file().stat().st_mode & 0o777, 0o600)

    def test_the_phone_token_is_kept_and_a_ring_is_pushed_to_it(self):
        import http.client
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from commandcenter import fcm, inbox

        def post(headers):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("POST", "/api/phone/fcm-token", body=json.dumps({"token": "tok:" + "a" * 40}),
                         headers=dict(headers, **{"Content-Type": "application/json"}))
            code = conn.getresponse().status
            conn.close()
            return code
        # An agent on this laptop may not set it; the phone over the tailnet may.
        self.assertEqual(post({}), 403)
        self.assertIsNone(fcm.token())
        self.assertEqual(post({"X-Forwarded-For": "fd7a:115c:a1e0::2"}), 200)
        self.assertEqual(fcm.token(), "tok:" + "a" * 40)
        self.assertEqual(fcm._token_file().stat().st_mode & 0o777, 0o600)

        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()).decode()
        fcm._key_file().write_text(json.dumps({"client_email": "x@y", "private_key": pem,
                                               "token_uri": "https://oauth.test/token",
                                               "project_id": "proj"}))
        sent = []

        def google(url, data, headers, timeout=10):
            sent.append((url, data, headers))
            return 200, (b'{"access_token": "at", "expires_in": 3600}' if "oauth" in url else b"{}")
        real = fcm._http
        fcm._http = google
        self.addCleanup(setattr, fcm, "_http", real)
        fcm._access.update(token=None, until=0.0)
        self.addCleanup(fcm._access.update, token=None, until=0.0)
        threads = []
        real_ring = fcm.ring
        fcm.ring = lambda r: threads.append(real_ring(r))
        self.addCleanup(setattr, fcm, "ring", real_ring)

        inbox.add("job-search", "The offer letter must be signed in 30 minutes.", urgency="urgent")
        for t in threads:
            t.join(5)
        url, data, headers = sent[-1]
        self.assertEqual(url, "https://fcm.googleapis.com/v1/projects/proj/messages:send")
        self.assertEqual(headers["Authorization"], "Bearer at")
        msg = json.loads(data)["message"]
        self.assertEqual(msg["android"]["priority"], "high")
        self.assertNotIn("notification", msg)
        self.assertEqual(msg["data"]["call"], inbox.ringing()["call"])
        self.assertTrue(all(isinstance(v, str) for v in msg["data"].values()))


class AlarmTask(test_voice.Routes):
    """Every alarm is linked to a task; the alarm screen talks to the agent that set it; half an
    hour after Stop an open task means the front desk calls."""

    def setUp(self):
        super().setUp()
        from commandcenter import broker, inbox
        self.sent = []
        real = broker.send
        broker.send = lambda agent, text, wake=False: self.sent.append((agent, text, wake)) or "sent"
        self.addCleanup(setattr, broker, "send", real)
        self.urgent = []
        real_add = inbox.add
        inbox.add = lambda agent, text, **kw: self.urgent.append((agent, text, kw)) or {"id": "x"}
        self.addCleanup(setattr, inbox, "add", real_add)

    def test_an_alarm_with_no_task_makes_one_and_links_it(self):
        from commandcenter import tasks
        got = phone.alarm(7, 0, "gym")
        task = tasks.get(got["task"])
        self.assertEqual(task["title"], "gym")
        self.assertEqual(task["state"], "mine")
        row = phone.commands()["commands"][0]
        self.assertEqual((row["task"], row["title"]), (task["id"], "gym"))

    def test_a_bare_wake_up_has_no_task_and_no_call(self):
        got = phone.alarm(6, 15)
        self.assertEqual(got["task"], "")
        phone.stopped(got["id"])
        clock.freeze(clock.now() + phone.CHECK_AFTER)
        phone.stop_check(got["id"])
        self.assertEqual(self.urgent, [])

    def test_an_alarm_for_a_task_he_has_uses_it(self):
        from commandcenter import tasks
        task = tasks.add_mine("Install the jet shower", brief="Use set_alarm.")
        got = phone.alarm(18, 0, "shower", task_id=task["id"])
        self.assertEqual(got["task"], task["id"])
        self.assertEqual(phone.commands()["commands"][0]["title"], "Install the jet shower")

    def test_the_same_alarm_for_a_task_twice_books_once(self):
        from commandcenter import tasks
        task = tasks.add_mine("Fold the comments", brief="Use set_alarm.")
        first = phone.alarm(11, 0, task_id=task["id"])
        again = phone.alarm(11, 0, task_id=task["id"])
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(len(phone.commands()["commands"]), 1)
        # Off, then on again: one row, the new one; and an off alarm can be swiped away.
        phone.cancel(first["id"])
        back = phone.alarm(11, 0, task_id=task["id"])
        ids = [a["id"] for a in phone.alarm_listing()["items"] if a.get("task") == task["id"]]
        self.assertEqual(ids, [back["id"]])
        phone.cancel(back["id"])
        phone.forget(back["id"])
        self.assertEqual([a for a in phone.alarm_listing()["items"] if a.get("task") == task["id"]], [])

    def test_an_unknown_task_is_refused(self):
        with self.assertRaises(ValueError):
            phone.alarm(18, 0, "x", task_id="nope")

    def test_a_second_alarm_with_the_same_label_links_the_same_task(self):
        a = phone.alarm(7, 0, "gym")
        b = phone.alarm(19, 0, "Gym")
        self.assertEqual(a["task"], b["task"])

    def test_the_prompt_box_goes_to_the_agent_that_set_it(self):
        self.agent("box")
        got = phone.alarm(7, 0, "gym", by="box")
        said = phone.prompt(got["id"], "move it to 8")
        self.assertEqual(said["to"], "box")
        self.assertEqual(self.sent[0][0], "box")
        self.assertIn("move it to 8", self.sent[0][1])
        self.assertTrue(self.sent[0][2])

    def test_an_agent_on_loopback_cannot_speak_from_the_alarm_screen(self):
        got = phone.alarm(7, 0, "gym")
        for what in ("prompt", "stopped", "done"):
            code, _ = self.hit("POST", f"/api/phone/alarm/{got['id']}/{what}", {"text": "x"})
            self.assertEqual(code, 403)
        self.assertEqual(self.sent, [])

    def test_a_snoozed_alarm_is_still_the_same_alarm(self):
        got = phone.alarm(7, 0, "gym")
        self.assertTrue(phone.stopped(f"{got['id']}-snooze-1792200000000")["ok"])

    def test_stopped_and_not_ticked_wakes_the_owner(self):
        """18 Oct 2026: the owner is told and decides, so it can tick on his yes."""
        from commandcenter import owners
        sent = []
        real = owners._deliver
        owners._deliver = lambda agent, text, hot: sent.append((agent, text, hot))
        self.addCleanup(setattr, owners, "_deliver", real)
        got = phone.alarm(7, 0, "gym")
        phone.stopped(got["id"])
        clock.freeze(clock.now() + phone.CHECK_AFTER)
        phone.stop_check(got["id"])
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0][0], sent[0][2]), ("personal-assistant", True))
        self.assertIn("The owner stopped its alarm", sent[0][1])
        self.assertEqual(self.urgent, [], "no call from here")
        phone.stop_check(got["id"])
        self.assertEqual(len(sent), 1, "once only")

    def test_done_on_the_alarm_ticks_its_task(self):
        """Completing an alarm also completes its linked task."""
        from commandcenter import tasks
        got = phone.alarm(7, 0, "gym")
        self.assertEqual(phone.ticked(got["id"])["said"], "Ticked: gym")
        self.assertEqual(tasks.get(got["task"])["state"], "ticked")
        clock.freeze(clock.now() + phone.CHECK_AFTER)
        self.assertIsNone(phone.stop_check(got["id"]))
        # The phone reports the final state to the linked task.
        from unittest.mock import patch
        from commandcenter import broker, registry
        bare = phone.alarm(6, 15)
        with phone._lock:
            kept = phone._alarms(); kept[phone._base(bare["id"])]["by"] = "researcher"; phone._save_alarms(kept)
        with patch.object(registry, "get", return_value={"id": "researcher"}), \
                patch.object(broker, "send") as send:
            self.assertEqual(phone.ticked(bare["id"])["said"], "Told researcher: done")
        self.assertIn("pressed Done on your 06:15 alarm", send.call_args.args[1])

    def test_ticked_in_time_means_no_call(self):
        from commandcenter import tasks
        got = phone.alarm(7, 0, "gym")
        phone.stopped(got["id"])
        tasks.tick(got["task"])
        clock.freeze(clock.now() + phone.CHECK_AFTER)
        phone.stop_check(got["id"])
        self.assertEqual(self.urgent, [])

    def test_a_tick_a_drop_or_a_move_takes_back_the_alarms_not_rung(self):
        """22 Oct 2026: he was woken for things already done."""
        from commandcenter import tasks
        phone.start()
        gym = phone.alarm(7, 0, "gym")
        again = phone.alarm(8, 0, task_id=gym["task"])
        tea = phone.alarm(9, 0, "tea")
        tasks.tick(gym["task"])
        sent = [c["alarm"] for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"]
        self.assertEqual(sorted(sent), sorted([gym["id"], again["id"]]))
        self.assertNotIn(gym["id"], [c["id"] for c in phone.commands()["commands"]],
                         "an alarm not fetched yet is never handed out")
        tasks.move(tea["task"], phone._alarms()[tea["id"]]["due"])
        self.assertEqual(phone.open_alarms(tea["task"])[0]["id"], tea["id"], "one at the new time stays")
        tasks.dismiss(tea["task"])
        self.assertEqual(phone.open_alarms(tea["task"]), [])

    def test_a_cancel_waits_for_the_phone_while_its_alarm_is_ahead(self):
        """9 Nov 2026: a cancel not fetched in six hours was dropped, and the alarm rang."""
        import datetime
        at = datetime.datetime.fromtimestamp(clock.now() + 20 * 3600)
        got = phone.alarm(at.hour, at.minute, "gym")
        phone.cancel(got["id"])
        clock.freeze(clock.now() + phone.COMMAND_TTL + 3600)
        sent = [c["alarm"] for c in phone.commands()["commands"] if c["kind"] == "cancel_alarm"]
        self.assertEqual(sent, [got["id"]])

    def test_desk_ticks_it_from_his_answer(self):
        from commandcenter import tasks
        got = phone.alarm(7, 0, "gym")
        said = voice.call("task_tick", {"task": "gym"})
        self.assertTrue(said["ok"])
        self.assertEqual(tasks.get(got["task"])["state"], "ticked")

    def test_not_done_passes_his_words_to_the_agent_that_set_it(self):
        self.agent("box")
        phone.alarm(7, 0, "gym", by="box")
        said = voice.call("task_later", {"task": "gym", "words": "tomorrow at six"})
        self.assertEqual(said["agent"], "box")
        self.assertIn("tomorrow at six", self.sent[0][1])

    def test_not_done_on_an_alarm_desk_set_comes_back_to_desk(self):
        got = voice.call("set_alarm", {"hour": 7, "minute": 0, "label": "gym"})
        said = voice.call("task_later", {"task": "gym", "words": "at nine"})
        self.assertIn(got["task"], said["said"])
        self.assertEqual(self.sent, [])

    def test_a_prompt_with_no_agent_to_take_it_is_refused_in_words(self):
        got = phone.alarm(7, 0, "gym")
        with self.assertRaisesRegex(ValueError, "no agent called personal-assistant"):
            phone.prompt(got["id"], "hi")

    def test_a_check_missed_while_the_daemon_was_down_is_dropped(self):
        got = phone.alarm(7, 0, "gym")
        phone.stopped(got["id"])
        clock.freeze(clock.now() + phone.CHECK_AFTER + 7200)
        armed = []
        real = phone._arm
        phone._arm = lambda key, wait: armed.append(key)
        self.addCleanup(setattr, phone, "_arm", real)
        phone.rearm()
        self.assertEqual(armed, [])

    def test_an_agent_floats_itself_once_and_a_delegate_may_not(self):
        import tempfile
        from commandcenter import delegates, registry
        me = registry.create(name="floater", cwd=tempfile.mkdtemp())["id"]
        first = phone.float_agent(me)
        again = phone.float_agent(me)
        waiting = [c for c in phone.commands()["commands"] if c["kind"] == "float"]
        self.assertEqual([c["id"] for c in waiting], [again["id"]])
        self.assertNotEqual(first["id"], again["id"])
        with self.assertRaises(ValueError):
            phone.float_agent("nobody-here")
        self.assertIn("/api/phone/float", delegates._REACH)

    def test_an_alarm_for_a_ticked_task_is_refused(self):
        """9 Nov 2026: an alarm set just after the tick rang for a task that was done."""
        from unittest.mock import patch
        from commandcenter import tasks
        owner = self.agent("assistant")
        task = tasks.add_mine("Pay rent", by=owner["id"], due=clock.now())
        tasks.tick(task["id"])
        with patch.object(phone, "_arm_check"), self.assertRaisesRegex(ValueError, "closed"):
            phone.alarm(12, 0, "Pay rent", owner["id"], task["id"])
