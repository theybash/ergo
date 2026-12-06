"""A file the owner sent an agent can be shown back to him in the chat, from that agent's inbox only."""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from commandcenter import files, server
from tests.harness import Case


class InboxFile(Case):
    def setUp(self):
        super().setUp()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.port = httpd.server_address[1]
        self.rec = self.agent("personal-assistant")
        box = Path(self.rec["cwd"]) / ".platform" / "inbox" / self.rec["id"]
        box.mkdir(parents=True)
        (box / "shot.jpg").write_bytes(b"\xff\xd8 a screenshot")

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        reply = conn.getresponse()
        data = reply.read()
        conn.close()
        return reply.status, data

    def test_the_inbox_file_is_served_only_when_asked_for_the_inbox(self):
        self.assertEqual(self.get("/file/personal-assistant/shot.jpg?box=inbox"),
                         (200, b"\xff\xd8 a screenshot"))
        self.assertEqual(self.get("/file/personal-assistant/shot.jpg")[0], 404)
        self.assertEqual(self.get("/file/personal-assistant/..%2F..%2Fsecrets?box=inbox")[0], 404)

    def test_file_removal_rejects_unknown_boxes(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/api/agents/personal-assistant/unfile",
                     json.dumps({"which": "archive", "name": "shot.jpg"}))
        reply = conn.getresponse()
        self.assertEqual(reply.status, 400)
        self.assertEqual(json.loads(reply.read())["error"], "file box must be inbox or outbox")

    def test_a_box_must_be_a_directory_in_the_workspace(self):
        box = files.inbox(self.rec)
        contents = box.with_name("other")
        box.rename(contents)
        box.symlink_to(contents, target_is_directory=True)
        self.assertEqual(files.listing(self.rec, "inbox"), [])
        self.assertEqual(self.get("/file/personal-assistant/shot.jpg?box=inbox")[0], 404)

    def test_a_thumbnail_is_a_small_jpeg_and_the_tap_gets_the_whole_file(self):
        import io
        from PIL import Image
        big = Image.new("RGB", (2400, 1600), (40, 160, 120))
        buf = io.BytesIO()
        big.save(buf, "PNG")
        box = Path(self.rec["cwd"]) / ".platform" / "inbox" / self.rec["id"]
        (box / "big.png").write_bytes(buf.getvalue())
        code, small = self.get("/file/personal-assistant/big.png?box=inbox&thumb=1")
        self.assertEqual(code, 200)
        with Image.open(io.BytesIO(small)) as got:
            self.assertEqual((got.format, got.size[0]), ("JPEG", 480))
        code, whole = self.get("/file/personal-assistant/big.png?box=inbox")
        self.assertEqual(whole, buf.getvalue())
        # Not a picture: the thumb asks for the file itself.
        self.assertEqual(self.get("/file/personal-assistant/shot.jpg?box=inbox&thumb=1")[0], 200)

    def test_a_thumbnail_failure_serves_the_entire_original(self):
        content = b"Fixture with a .jpg name but no JPEG header"
        (files.inbox(self.rec) / "broken.jpg").write_bytes(content)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/file/personal-assistant/broken.jpg?box=inbox&thumb=1")
        reply = conn.getresponse()
        self.assertEqual((reply.status, reply.read()), (200, content))

    def test_a_byte_range_is_served_so_a_video_can_jump(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/file/personal-assistant/shot.jpg?box=inbox", headers={"Range": "bytes=4-7"})
        reply = conn.getresponse()
        self.assertEqual((reply.status, reply.read()), (206, b" scr"))
        self.assertEqual(reply.getheader("Content-Range"), "bytes 4-7/15")
        conn.close()

    def test_download_reads_large_files_in_bounded_chunks(self):
        from contextlib import contextmanager
        from unittest.mock import Mock, patch

        data = b"x" * (files.CHUNK * 2 + 13)
        (files.inbox(self.rec) / "large.bin").write_bytes(data)
        original = files.open_download
        opened = []

        @contextmanager
        def tracking(*args):
            with original(*args) as source:
                observed = Mock(wraps=source)
                opened.append(observed)
                yield observed

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        with patch.object(files, "open_download", side_effect=tracking):
            conn.request("GET", "/file/personal-assistant/large.bin?box=inbox")
            reply = conn.getresponse()
            self.assertEqual((reply.status, reply.read()), (200, data))
        self.assertEqual([call.args[0] for call in opened[0].read.call_args_list],
                         [files.CHUNK, files.CHUNK, 13])

    def test_a_unicode_filename_survives_the_download_header(self):
        name = "नोट.txt"
        (files.inbox(self.rec) / name).write_text("a note")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", f"/file/personal-assistant/{quote(name)}?box=inbox")
        reply = conn.getresponse()
        self.assertEqual((reply.status, reply.read()), (200, b"a note"))
        self.assertIn(f"filename*=UTF-8''{quote(name)}", reply.getheader("Content-Disposition"))

    def test_a_file_upload_needs_a_declared_length(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("PUT", "/api/agents/personal-assistant/inbox/new.txt")
        conn.endheaders()
        reply = conn.getresponse()
        self.assertEqual(reply.status, 411)
        self.assertEqual(reply.getheader("Connection"), "close")
        self.assertFalse((files.inbox(self.rec) / "new.txt").exists())


    def test_a_call_recording_needs_the_same_upload_length(self):
        from unittest.mock import patch

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("PUT", "/api/voice/recording/fixture")
        conn.putheader("X-Forwarded-For", "fd7a:115c:a1e0::2")
        with patch.object(server.voice, "save_recording") as save:
            conn.endheaders()
            reply = conn.getresponse()
            self.assertEqual(reply.status, 411)
            self.assertEqual(reply.getheader("Connection"), "close")
            reply.read()
            save.assert_not_called()
