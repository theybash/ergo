"""A reload replaces code, never the running service objects."""
import http.client
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from commandcenter import broker, cords, reloading, server
from tests.harness import Case


class Reload(Case):
    def test_console_reload_preserves_state_and_updates_live_tools_and_keepalive_routes(self):
        probe = object.__new__(server.Handler)
        probe.server = SimpleNamespace(RequestHandlerClass=server.Handler)
        with patch.object(BaseHTTPRequestHandler, "parse_request", return_value=True):
            self.assertTrue(reloading.parse_request(probe))
            self.assertIsInstance(probe._diagnosis_started, float)
        original = Path(server.__file__)
        source = original.read_text()
        path = self.dir / "server.py"
        path.write_text(source.replace('server_version = "', 'server_version = "Reloaded '))
        tools = self.dir / "tools.py"
        tool_source = original.with_name("tools.py").read_text()
        tools.write_text(tool_source)
        handler = type("Initial", (server.Handler,), {"parse_request": reloading.parse_request})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        httpd.daemon_threads = True
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        connection = http.client.HTTPConnection(*httpd.server_address, timeout=4)
        self.addCleanup(connection.close)
        marker = self.dir / "var" / "reload" / "current.json"
        env = dict(os.environ, PLATFORM_RELOAD_FILE=str(marker))
        child = subprocess.Popen([sys.executable, str(original.with_name("tools.py"))],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env)
        def close_child():
            child.stdin.close()
            child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()
        self.addCleanup(close_child)
        def rpc(message):
            child.stdin.write((json.dumps(message) + "\n").encode())
            child.stdin.flush()
        def receive():
            self.assertTrue(select.select([child.stdout], [], [], 5)[0], "MCP response timed out")
            return json.loads(child.stdout.readline())
        rpc({"id": 1, "method": "initialize"})
        self.assertTrue(receive()["result"]["capabilities"]["tools"]["listChanged"])
        hub, broker_module, cords_module = server.hub, broker, cords
        def post(headers=None, conn=connection):
            conn.request("POST", "/api/reload", "{}", headers=headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        with patch.object(server, "__file__", str(path)):
            self.assertEqual(post()[0], 403)
            headers = {"X-Forwarded-For": "fd7a:115c:a1e0::1"}
            self.assertEqual(post({**headers, "X-Platform-Agent": "registered-or-not"})[0], 403)
            status, result = post(headers)
            self.assertEqual(status, 200, result)
            self.assertEqual(receive()["method"], "notifications/tools/list_changed")
            self.assertIs(server.hub, hub)
            self.assertIs(server.broker, broker_module)
            self.assertIs(server.cords, cords_module)
            self.assertTrue(thread.is_alive())
            self.assertIn("Reloaded", httpd.RequestHandlerClass.server_version)
            # The same open connection must use new route code on its next request.
            path.write_text(source.replace('"reload is console only"', '"new route guard"'))
            tools.write_text(tool_source.replace('"name": "command-center"', '"name": "new-tools"'))
            other = http.client.HTTPConnection(*httpd.server_address, timeout=4)
            self.addCleanup(other.close)
            self.assertEqual(post(headers, other)[0], 200)
            self.assertEqual(receive()["method"], "notifications/tools/list_changed")
            self.assertEqual(post()[1]["error"], "new route guard")
            rpc({"id": 2, "method": "initialize"})
            self.assertEqual(receive()["result"]["serverInfo"]["name"], "new-tools")
            # New MCP processes use the approved artifact too, not later disk edits.
            restarted = subprocess.run([sys.executable, str(original.with_name("tools.py"))],
                                       input=b'{"id":3,"method":"initialize"}\n',
                                       capture_output=True, env=env, timeout=5, check=True)
            self.assertEqual(json.loads(restarted.stdout)["result"]["serverInfo"]["name"], "new-tools")
            previous = httpd.RequestHandlerClass
            generation = marker.read_text()
            tools.write_text("not valid python ?")
            self.assertEqual(post(headers)[0], 409)
            self.assertIs(httpd.RequestHandlerClass, previous)
            self.assertEqual(marker.read_text(), generation)
            tools.write_text(tool_source)
            path.write_text("not valid python ?")
            self.assertEqual(post(headers)[0], 409)
            self.assertIs(httpd.RequestHandlerClass, previous)
