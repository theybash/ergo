"""The event stream sends what changed, when it changed, and nothing while nothing does."""

import codecs
import http.client
import json
import socket
import threading
import time
import unittest
import zlib
from unittest.mock import Mock, patch

from commandcenter import server
from tests import test_voice


class Diff(unittest.TestCase):
    def test_nothing_changed_is_none(self):
        s = {"agents": [{"id": "a", "working": False}], "jobs": [], "inbox": {"untold": 0}}
        self.assertIsNone(server.state_diff(s, json.loads(json.dumps(s))))

    def test_one_field_of_one_agent_goes_alone(self):
        old = {"agents": [{"id": "a", "working": False, "last_message": "x" * 500},
                          {"id": "b", "working": False}]}
        new = {"agents": [{"id": "a", "working": True, "last_message": "x" * 500},
                          {"id": "b", "working": False}]}
        self.assertEqual(server.state_diff(old, new), {"agents": {"a": {"working": True}}})

    def test_a_new_agent_goes_whole_and_a_gone_one_as_none_with_the_order(self):
        old = {"agents": [{"id": "a", "n": 1}, {"id": "b", "n": 2}]}
        new = {"agents": [{"id": "c", "n": 3}, {"id": "a", "n": 1}]}
        got = server.state_diff(old, new)
        self.assertEqual(got["agents"], {"c": {"id": "c", "n": 3}, "b": None})
        self.assertEqual(got["agents_order"], ["c", "a"])

    def test_a_field_that_went_away_is_sent_as_none(self):
        got = server.state_diff({"jobs": [{"id": "j", "x": 1}]}, {"jobs": [{"id": "j"}]})
        self.assertEqual(got, {"jobs": {"j": {"x": None}}})

    def test_whole_keys_go_whole_when_changed(self):
        got = server.state_diff({"inbox": {"untold": 0}, "hidden": []},
                                {"inbox": {"untold": 1}, "hidden": []})
        self.assertEqual(got, {"inbox": {"untold": 1}})


class Hub(unittest.TestCase):
    def test_a_client_gets_only_its_topics(self):
        hub = server.EventHub()
        phone = hub.add({"phone"})
        old = hub.add()
        hub.publish("agents")
        hub.publish("health", {"cpu": 1})
        hub.publish("phone", {"x": 1}, topic="phone")
        self.assertEqual(phone.get_nowait(), ("phone", {"x": 1}))
        self.assertTrue(phone.empty())
        self.assertEqual([old.get_nowait()[0] for _ in range(2)], ["agents", "health"])
        self.assertTrue(old.empty())

    def test_health_is_wanted_only_when_someone_asks(self):
        hub = server.EventHub()
        hub.add({"state"})
        self.assertFalse(hub.wants("health"))
        hub.add({"state", "health"})
        self.assertTrue(hub.wants("health"))

    def test_a_disconnect_during_headers_releases_the_stream(self):
        hub = server.EventHub()
        handler = object.__new__(server.Handler)
        handler.headers = {"Host": "x", "Sec-Fetch-Site": "same-origin"}
        handler.client_address = ("127.0.0.1", 12345)
        handler.connection = Mock()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock(side_effect=BrokenPipeError)
        with patch.object(server, "hub", hub):
            handler.events({"topics": ["state"]})
        self.assertFalse(hub.wants("state"))
        self.assertTrue(handler.close_connection)
        handler.connection.settimeout.assert_called_once_with(server.config.EVENTS_KEEPALIVE)

    def test_a_slow_fleet_sample_cannot_replace_a_later_one(self):
        hub = server.EventHub()
        hub.add({"state"})
        feed = server.Feed()
        entered = threading.Event()
        release = threading.Event()
        later_done = threading.Event()

        def first():
            entered.set()
            release.wait(2)
            return {"agents": [{"id": "box", "working": False}]}

        new = {"agents": [{"id": "box", "working": True}]}

        def look_later():
            feed.look()
            later_done.set()

        calls = iter((first, lambda: new))
        with patch.object(server, "hub", hub), patch.object(
                server, "full_state", side_effect=lambda **_: next(calls)()):
            earlier = threading.Thread(target=feed.look)
            later = threading.Thread(target=look_later)
            earlier.start()
            try:
                self.assertTrue(entered.wait(2))
                later.start()
                later_done.wait(0.15)
            finally:
                release.set()
                earlier.join(2)
                if later.ident is not None:
                    later.join(2)

        self.assertTrue(later_done.is_set())
        self.assertEqual(feed.state, new)


class Reader:
    """One open stream, read frame by frame, through one gzip decoder when it is gzipped."""

    def __init__(self, port, topics, gz, agent=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=0.3)
        self.sock.sendall((f"GET /api/events?topics={topics} HTTP/1.1\r\nHost: x\r\n"
                           + ("Accept-Encoding: gzip\r\n" if gz else "")
                           + (f"X-Platform-Agent: {agent}\r\n" if agent else "Sec-Fetch-Site: same-origin\r\n")
                           + "\r\n").encode())
        self.unpack = zlib.decompressobj(31) if gz else None
        self.decode = codecs.getincrementaldecoder("utf-8")()
        self.head, self.body, self.text, self.wire = b"", False, "", 0

    def frames(self, want, seconds=3):
        end = time.monotonic() + seconds
        out = []
        while True:
            while "\n\n" in self.text:
                frame, self.text = self.text.split("\n\n", 1)
                if frame.startswith("event:"):
                    name, data = frame.split("\n", 1)
                    out.append((name[7:], json.loads(data[6:])))
            if (self.body and len(out) >= want) or time.monotonic() >= end:
                return out
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                return out
            if not self.body:
                self.head += chunk
                if b"\r\n\r\n" not in self.head:
                    continue
                self.head, chunk = self.head.split(b"\r\n\r\n", 1)
                self.body = True
            self.wire += len(chunk)
            self.text += self.decode.decode(self.unpack.decompress(chunk) if self.unpack else chunk)

    def close(self):
        self.sock.close()


class StreamReader(unittest.TestCase):
    def test_split_frames_and_characters_are_kept_for_the_next_read(self):
        sock = Mock()
        sock.recv.side_effect = [b"HTTP/1.1 200 OK\r\n",
                                 b"\r\n: open\n\nevent: tasks\ndata: 1\n\n"
                                 b'event: tasks\ndata: "\xc3',
                                 b'\xa9"\n\n']
        with patch.object(socket, "create_connection", return_value=sock):
            reader = Reader(1, "tasks", gz=False)
        self.assertEqual(reader.frames(1), [("tasks", 1)])
        self.assertEqual(reader.frames(1), [("tasks", "é")])


class Stream(test_voice.Routes):
    def reader(self, topics, gz=True, agent=None):
        r = Reader(self.port, topics, gz, agent=agent)
        self.addCleanup(r.close)
        return r

    def test_a_state_client_gets_the_whole_state_first_then_nothing_while_nothing_changes(self):
        r = self.reader("state")
        got = r.frames(1)
        self.assertIn(b"Content-Encoding: gzip", r.head)
        self.assertEqual(got[0][0], "full")
        self.assertIn("agents", got[0][1])
        self.assertNotIn("health", got[0][1])
        server.feed.look()
        self.assertEqual(r.frames(1, seconds=0.5), [])

    def test_live_task_cards_reach_the_house_agents_and_console(self):
        from commandcenter import registry, tasks

        personal = self.agent("personal-box")["id"]
        folder = self.dir / "ergo-work" / "work-box"
        folder.mkdir(parents=True)
        work = registry.create(name="work-box", cwd=str(folder))["id"]
        creator = self.agent("creator")["id"]
        assistant = self.agent("personal-assistant")["id"]
        cases = [(agent, ["personal", "work"]) for agent in (personal, work, creator, assistant, None)]
        readers = []
        for agent, sides in cases:
            reader = self.reader("tasks", gz=False, agent=agent)
            self.assertEqual(reader.frames(0), [])
            self.assertIn(b"200 OK", reader.head)
            readers.append((agent, sides, reader))
        tasks.on_change(lambda event, payload: server.hub.publish("tasks", payload, topic="tasks"))
        cards = {"personal": tasks.add_mine("Personal fixture", by=personal)["id"],
                 "work": tasks.add_mine("Work fixture", by=work)["id"]}
        server.hub.publish("tasks", {"event": "replied", "task": {"id": cards["work"]}},
                           topic="tasks")
        server.hub.publish("barrier", {}, topic="tasks")
        for agent, sides, reader in readers:
            with self.subTest(agent=agent):
                want = [cards[side] for side in sides] + ([cards["work"]] if "work" in sides else [])
                frames = reader.frames(len(want) + 1)
                self.assertEqual(frames[-1], ("barrier", {}))
                self.assertEqual([payload["task"]["id"] for event, payload in frames[:-1]], want)

    def test_agent_events_only_include_its_own_thread_notices(self):
        first = self.agent("first")["id"]
        second = self.agent("second")["id"]
        reader = self.reader("", gz=False, agent=first)
        reader.frames(0)
        server.hub.publish("threads", {"agent": second}, topic="tasks")
        server.hub.publish("threads", {"agent": first}, topic="tasks")
        self.assertEqual(reader.frames(1), [("threads", {"agent": first})])

    def test_native_phone_receives_its_digest_through_the_console_proxy(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        self.addCleanup(conn.close)
        conn.request("GET", "/api/events?topics=phone",
                     headers={"X-Forwarded-For": "fd7a:115c:a1e0::2"})
        reply = conn.getresponse()
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.readline(), b": open\n")
        self.assertEqual(reply.readline(), b"\n")
        self.assertEqual(reply.readline(), b"event: phone\n")

    def test_a_phone_client_hears_an_alarm_at_once(self):
        from commandcenter import phone
        r = self.reader("phone")
        first = r.frames(1)
        self.assertEqual(first[0], ("phone", first[0][1]))
        self.assertEqual(first[0][1]["commands"], [])
        phone.alarm(7, 15, "gym")
        server.feed.look()
        got = [d for e, d in r.frames(1) if e == "phone" and d["commands"]]
        self.assertEqual([c["hour"] for c in got[-1]["commands"]], [7])

    def test_phone_reconnect_skips_old_digests_already_covered_by_the_snapshot(self):
        def snapshot():
            server.hub.publish("phone", (1, {"commands": [{"id": "old"}]}), topic="phone")
            server.hub.publish("phone", (3, {"commands": [{"id": "new"}]}), topic="phone")
            return 0, None, 2, {"commands": []}

        with patch.object(server.feed, "current", side_effect=snapshot):
            frames = self.reader("phone").frames(2)
        self.assertEqual(frames, [
            ("phone", {"commands": []}),
            ("phone", {"commands": [{"id": "new"}]}),
        ])

    def test_an_old_console_still_gets_its_pings(self):
        r = self.reader("", gz=False)
        r.frames(0, seconds=0.3)
        server.hub.publish("agents")
        self.assertEqual(r.frames(1)[0][0], "agents")


class Json(test_voice.Routes):
    def test_a_large_answer_is_gzipped_for_a_client_that_takes_it(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/state", headers={"Accept-Encoding": "gzip"})
        reply = conn.getresponse()
        body = reply.read()
        conn.close()
        if reply.getheader("Content-Encoding") == "gzip":
            body = zlib.decompress(body, 31)
        else:
            self.assertLessEqual(len(body), 1024)
        self.assertIn("agents", json.loads(body))

    def test_a_client_that_does_not_take_gzip_gets_plain_json(self):
        code, got = self.hit("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertIn("agents", got)


if __name__ == "__main__":
    unittest.main()
