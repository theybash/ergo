"""A slow WebSocket reader must release the thread that sends to it."""

import socket
import threading
import unittest
from unittest.mock import patch

from commandcenter import ws


class SlowReader(unittest.TestCase):
    def test_a_stalled_peer_releases_the_sender_and_the_reader(self):
        server, peer = socket.socketpair()
        with server, peer, patch.object(ws, "WRITE_TIMEOUT", 0.05):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            stream = ws.WebSocket(server)
            sent, received = [], []
            writer = threading.Thread(target=lambda: sent.append(stream.send_bytes(b"x" * 80000)))
            reader = threading.Thread(target=lambda: received.append(stream.recv()))
            writer.start()
            reader.start()
            writer.join(1)
            reader.join(1)
            self.assertEqual(sent, [False])
            self.assertEqual(received, [None])
            self.assertTrue(stream.closed)
