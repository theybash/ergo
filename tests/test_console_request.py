"""The console accepts its own host and browser requests from its own page."""

import socket
from unittest.mock import Mock, patch

from commandcenter import config, server
from tests.harness import Case


class ConsoleRequest(Case):
    def test_host_and_origin_checks_protect_writes_and_websockets(self):
        host = socket.gethostname().lower().split(".", 1)[0] + ".test.ts.net:8443"
        ws = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "fixture"}
        proxy = {"X-Forwarded-For": "fd7a:115c:a1e0::2"}
        handler = server.Handler.__new__(server.Handler)
        handler.client_address = ("127.0.0.1", 12345)
        handler.request_version = "HTTP/1.1"

        def allowed(method, **headers):
            handler.command = method
            handler.headers = headers
            return handler.allowed()

        self.assertTrue(allowed("GET", Host=host, **{"Sec-Fetch-Site": "cross-site"}))
        self.assertTrue(allowed("POST", Host=host, Origin="https://" + host))
        self.assertTrue(allowed("GET", Host=host, Origin="https://" + host, **ws, **proxy))
        self.assertTrue(allowed("GET", Host="localhost:8085", Origin="http://localhost:8085", **ws))
        self.assertTrue(allowed("POST", Host="[::1]:8085"))
        self.assertTrue(allowed("GET", Host="laptop:8085"))
        self.assertFalse(allowed("POST", Host=host, **{"Sec-Fetch-Site": "same-site"}))
        for origin in (None, "", "null", "https://separate.test", "http://" + host):
            with self.subTest(origin=origin):
                header = {"Origin": origin} if origin is not None else {}
                self.assertFalse(allowed("GET", Host=host, **ws, **proxy, **header))
        self.assertFalse(allowed("POST", Host=host, Origin="null"))
        self.assertFalse(allowed("GET", Host="separate.test"))
        with patch.object(config, "HOSTS", frozenset({"proxy.test"})):
            self.assertTrue(allowed("GET", Host="proxy.test:8443"))

    def test_agent_headers_require_a_direct_local_connection(self):
        handler = server.Handler.__new__(server.Handler)
        handler.command = "GET"
        handler.request_version = "HTTP/1.1"
        for name in ("X-Platform-Agent", "X-Agent"):
            with self.subTest(header=name):
                handler.headers = {"Host": "localhost:8085", name: "personal-assistant"}
                handler.client_address = ("127.0.0.1", 12345)
                self.assertTrue(handler.allowed())
                handler.headers["X-Forwarded-For"] = "fd7a:115c:a1e0::2"
                self.assertFalse(handler.allowed())
                handler.client_address = ("fd7a:115c:a1e0::2", 12345)
                del handler.headers["X-Forwarded-For"]
                self.assertFalse(handler.allowed())
                del handler.headers[name]
                self.assertTrue(handler.allowed())

    def test_terminal_rejects_agent_headers_before_looking_up_the_terminal(self):
        handler = server.Handler.__new__(server.Handler)
        handler.fail = lambda _, status: status
        ws = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "fixture"}
        with patch.object(server.registry, "get") as lookup:
            for name in ("X-Platform-Agent", "X-Agent"):
                handler.headers = {**ws, name: "personal-assistant"}
                self.assertEqual(handler.terminal_socket("box", {}), 403)
            lookup.assert_not_called()

    def test_event_stream_requires_console_page_evidence_or_agent_identity(self):
        handler = server.Handler.__new__(server.Handler)
        handler.client_address = ("127.0.0.1", 12345)
        handler.fail = lambda _, status: status
        base = {"Host": "localhost:8085"}
        with patch.object(server.hub, "add") as subscribe:
            for headers in ({}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"},
                            {"Referer": "http://localhost:8080/page"}, {"X-Agent": "box"}):
                handler.headers = {**base, **headers}
                self.assertEqual(handler.events({"topics": ["tasks"]}), 403)
            handler.headers = {**base, "X-Platform-Agent": "box"}
            with patch.object(server.registry, "get", return_value={"id": "box"}):
                self.assertEqual(handler.events({"topics": ["state", "tasks"]}), 403)
                handler.headers["Origin"] = "http://localhost:8080"
                self.assertEqual(handler.events({"topics": ["tasks"]}), 403)
            proxy = {"X-Forwarded-For": "fd7a:115c:a1e0::2"}
            for name, value in (("Origin", "null"), ("Referer", "https://other.invalid/"),
                                ("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-Mode", "cors"),
                                ("sec-fetch-dest", "empty"), ("Sec-Fetch-User", "?1")):
                with self.subTest(header=name):
                    handler.headers = {**base, **proxy, name: value}
                    self.assertEqual(handler.events({"topics": ["phone"]}), 403)
            subscribe.assert_not_called()
        handler.connection = Mock()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock(side_effect=BrokenPipeError)
        for headers in ({"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://localhost:8085"},
                        {"Referer": "http://localhost:8085/tasks"}):
            handler.headers = {**base, **headers}
            handler.send_response.reset_mock()
            handler.events({"topics": ["tasks"]})
            handler.send_response.assert_called_once_with(200)
