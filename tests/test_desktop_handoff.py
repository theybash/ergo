"""Why an agent handed the owner the screen, for the Desktop tab (commandcenter/desktop.py)."""

import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from commandcenter import config, desktop, desktop_video, server
from commandcenter.ws import WebSocket


class Handoff(unittest.TestCase):
    def setUp(self):
        self.var, config.VAR = config.VAR, pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(setattr, config, "VAR", self.var)
        self.addCleanup(shutil.rmtree, config.VAR, True)

    def test_the_reason_is_kept_until_he_gives_it_back_or_it_grows_old(self):
        self.assertIsNone(desktop.asked("nova"))
        with self.assertRaises(ValueError):
            desktop.ask("nova", "  ")
        desktop.ask("nova", "sign in to\n LinkedIn", now=1000)
        self.assertEqual(desktop.asked("nova", now=1001)["reason"], "sign in to LinkedIn")
        self.assertIsNone(desktop.asked("assistant", now=1001))
        self.assertIsNone(desktop.asked("nova", now=1000 + desktop.HANDOFF_HOURS * 3600 + 1))
        self.assertTrue(desktop.given_back("nova"))
        self.assertFalse(desktop.given_back("nova"))
        self.assertIsNone(desktop.asked("nova", now=1001))

    def test_video_and_input_stay_behind_the_desktop_console_gate(self):
        handler = server.Handler.__new__(server.Handler)
        handler.headers = {"Upgrade": "websocket", "Connection": "Upgrade",
                           "Sec-WebSocket-Key": "fixture", "X-Platform-Agent": "nova"}
        handler.from_console = Mock(return_value=True)
        handler.fail = Mock(side_effect=lambda _, status: status)
        with (patch.object(server.registry, "get", return_value={"id": "nova"}),
              patch.object(desktop_video, "available", return_value=True),
              patch.object(server.WebSocket, "handshake") as handshake):
            for stream in ("h264", "input"):
                self.assertEqual(handler.desktop_socket("nova", stream), 403)
            handshake.assert_not_called()
        handler.headers.pop("X-Platform-Agent")
        with (patch.object(server.registry, "get", return_value={"id": "nova"}),
              patch.object(server.WebSocket, "handshake") as handshake):
            self.assertEqual(handler.desktop_socket("nova", "h264"), 503)
            handshake.assert_not_called()

    def test_a_closed_desktop_stream_shuts_down_its_transport(self):
        server, peer = socket.socketpair()
        with server, peer:
            desktop_stream = WebSocket(server)
            desktop_stream.closed = True
            desktop_stream.close()
            peer.settimeout(1)
            self.assertEqual(peer.recv(1), b"")

    def test_the_two_local_displays_can_be_set_for_stage(self):
        keys = ("PLATFORM_DISPLAY_PERSONAL", "PLATFORM_DISPLAY_WORK")
        with patch.dict(os.environ):
            for key in keys:
                os.environ.pop(key, None)
            self.assertEqual(config.desktop_displays(), {"personal": ":91", "work": ":92"})
            os.environ.update(zip(keys, (":95", ":96")))
            self.assertEqual(config.desktop_displays(), {"personal": ":95", "work": ":96"})
            os.environ[keys[0]] = ":96"
            with self.assertRaisesRegex(ValueError, "different X displays"):
                config.desktop_displays()
            os.environ[keys[0]] = "localhost:95"
            with self.assertRaisesRegex(ValueError, "local X display numbers"):
                config.desktop_displays()

    def test_desktop_view_must_match_the_agents_side_and_view_tags(self):
        records = {
            "personal": {"cwd": "/fixture/ergo/personal", "views": ["personal"]},
            "work": {"cwd": "/fixture/ergo-work/work", "views": ["work"]},
            "hidden-work": {"cwd": "/fixture/ergo-work/hidden", "views": ["demo"]},
        }
        handler = server.Handler.__new__(server.Handler)
        handler.headers = {"Upgrade": "websocket", "Connection": "Upgrade",
                           "Sec-WebSocket-Key": "fixture"}
        handler.from_console = Mock(return_value=True)
        handler.fail = Mock(side_effect=lambda _, status: status)
        with (patch.object(server.registry, "get", side_effect=records.get),
              patch.object(desktop_video, "available", return_value=True),
              patch.object(server.WebSocket, "handshake") as handshake,
              patch.object(desktop, "bridge") as vnc,
              patch.object(desktop_video, "bridge") as video):
            for agent, view in (("work", "unknown"), ("personal", "unknown"), ("work", "personal"),
                                ("personal", "work"), ("hidden-work", "work"), ("personal", "demo")):
                for stream in ("", "input", "h264"):
                    self.assertEqual(handler.desktop_socket(agent, stream, view), 404)
                self.assertEqual(handler.browser_socket(agent, view), 404)
            handshake.assert_not_called()
            # No view named opens an agent on its own side (23 Nov 2026, Researcher's live view).
            for agent, view in (("personal", ""), ("personal", "all"), ("personal", "personal")):
                with self.subTest(agent=agent, view=view):
                    for stream in ("", "input"):
                        handler.desktop_socket(agent, stream, view)
                        vnc.assert_called_with(handshake.return_value, agent, input_only=stream == "input")
                    handler.desktop_socket(agent, "h264", view)
                    video.assert_called_with(handshake.return_value, agent)

    def test_idle_vnc_keeps_a_live_peer_and_reaps_the_worker_when_it_stops_replying(self):
        workers = []
        popen = subprocess.Popen

        def start_worker(argv, **kwargs):
            workers.append(popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs))
            return workers[-1]

        remote, peer = socket.socketpair()
        with (remote, peer, peer.makefile("rb") as incoming,
              patch.object(desktop.browsers, "_ensure_display", return_value=":test"),
              patch.object(desktop.browsers, "keep_open"),
              patch.object(desktop, "_binary", return_value=("fixture", {})),
              patch.object(desktop, "PING_INTERVAL", .1),
              patch.object(desktop, "PEER_TIMEOUT", .6),
              patch.object(desktop.subprocess, "Popen", side_effect=start_worker)):
            stream = WebSocket(remote)
            thread = threading.Thread(target=desktop.bridge, args=(stream, "personal", True))
            thread.start()
            try:
                peer.settimeout(2)
                until = time.monotonic() + .8
                while time.monotonic() < until:
                    self.assertEqual(incoming.read(2), b"\x89\x00")
                    peer.sendall(b"\x8a\x80abcd")
                self.assertTrue(thread.is_alive())
                self.assertIsNone(workers[0].poll())
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(workers[0].returncode)
            finally:
                stream.close()
                thread.join(timeout=2)

    def test_encoder_is_killed_when_its_relay_cannot_start(self):
        workers = []
        popen = subprocess.Popen

        def start_worker(argv, **kwargs):
            workers.append(popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs))
            return workers[-1]

        remote, peer = socket.socketpair()
        with (remote, peer,
              patch.object(desktop.browsers, "_ensure_display", return_value=":test"),
              patch.object(desktop_video.subprocess, "Popen", side_effect=start_worker),
              patch.object(desktop_video.threading.Thread, "start",
                           side_effect=RuntimeError("cannot start new thread"))):
            try:
                with self.assertRaisesRegex(RuntimeError, "cannot start new thread"):
                    desktop_video.bridge(WebSocket(remote), "personal")
                self.assertIsNotNone(workers[0].returncode)
                self.assertTrue(workers[0].stdin.closed)
                self.assertTrue(workers[0].stdout.closed)
                self.assertTrue(desktop_video._encoder.acquire(blocking=False))
                desktop_video._encoder.release()
            finally:
                for worker in workers:
                    if worker.poll() is None:
                        worker.kill()
                        worker.wait()
