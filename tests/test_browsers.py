"""Each agent's own Chrome: a real window on a virtual screen, driven only by the daemon."""

import os
import http.client
import json
import shutil
import time
import unittest
import urllib.parse

from commandcenter import browsers, clock, config, registry
from tests import test_voice
from tests.harness import Case

PAGE = ("data:text/html," + urllib.parse.quote(
    "<title>Login test</title><h1>Sign in</h1>"
    "<label>Email <input id=u type=email value='me@example.com'></label>"
    "<label>Password <input id=p type=password value='hunter2'></label>"
    "<button onclick=\"document.title='clicked'\">Continue</button>"))

REAL = shutil.which("Xvfb") and shutil.which("google-chrome")


@unittest.skipUnless(REAL, "needs Xvfb and Chrome")
class RealChrome(unittest.TestCase):
    def setUp(self):
        import tempfile, pathlib
        self.var, config.VAR = config.VAR, pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(setattr, config, "VAR", self.var)
        self.addCleanup(shutil.rmtree, config.VAR, True)
        self.addCleanup(browsers.close_all)

    def test_a_snapshot_names_what_to_act_on_and_hides_a_password(self):
        got = browsers.run("tester", "open", {"url": PAGE})
        self.assertEqual(got["title"], "Login test")
        lines = got["elements"].splitlines()
        self.assertTrue(any('button "Continue"' in l for l in lines), lines)
        self.assertTrue(any('heading "Sign in"' in l for l in lines), lines)
        self.assertNotIn("hunter2", got["elements"])
        self.assertIn("me@example.com", got["elements"])

    def test_a_click_by_ref_works_and_a_dead_ref_is_refused(self):
        got = browsers.run("tester", "open", {"url": PAGE})
        ref = next(l.split()[0] for l in got["elements"].splitlines() if '"Continue"' in l)
        # This click only sets the title, so no load comes: waiting 3 s for one checks nothing.
        self.addCleanup(setattr, browsers, "CLICK_LOAD_WAIT", browsers.CLICK_LOAD_WAIT)
        browsers.CLICK_LOAD_WAIT = 0.3
        browsers.run("tester", "act", {"ref": ref})
        time.sleep(0.3)
        self.assertEqual(browsers.run("tester", "snapshot", {})["title"], "clicked")
        with self.assertRaises(RuntimeError):
            browsers.run("tester", "act", {"ref": "e999"})

    def test_a_screenshot_is_a_jpeg(self):
        browsers.run("tester", "open", {"url": PAGE})
        import base64
        data = base64.b64decode(browsers.run("tester", "screenshot", {})["image"])
        self.assertEqual(data[:2], b"\xff\xd8")

    def test_a_vault_protected_code_field_has_the_browser_capture_mask(self):
        page = "data:text/html," + urllib.parse.quote(
            '<label>One-time code <input id="code" value="fixture"></label>')
        browsers.run("tester", "open", {"url": page})
        browser = browsers.get("tester")
        field = browser.page("Runtime.evaluate", {"expression": "document.getElementById('code')"})
        browser.protect_field(field["result"]["objectId"])
        style = browser.page("Runtime.evaluate", {
            "expression": "getComputedStyle(document.getElementById('code')).webkitTextSecurity",
            "returnByValue": True,
        })
        self.assertEqual(style["result"]["value"], "disc")
        self.assertIn('value="(hidden)"', browser.snapshot()["elements"])

        first = browser.screenshot()
        browser.page("Runtime.evaluate", {
            "expression": "document.getElementById('code').value = 'samples'",
        })
        self.assertEqual(browser.screenshot(), first)

    def test_while_owner_has_control_the_agent_waits(self):
        browsers.run("tester", "open", {"url": PAGE})
        browsers.control("tester", True)
        with self.assertRaises(RuntimeError):
            browsers.run("tester", "snapshot", {})
        browsers.control("tester", False)
        self.assertIn("elements", browsers.run("tester", "snapshot", {}))


class Idle(unittest.TestCase):
    def test_failed_live_view_setup_leaves_the_window_free_to_idle(self):
        from unittest.mock import patch

        b = browsers.Browser("tester")
        b.alive = True
        with (patch.object(browsers, "get", return_value=b),
              patch.object(b, "page", side_effect=RuntimeError("browser window closed"))):
            with self.assertRaisesRegex(RuntimeError, "window closed"):
                browsers.watch("tester", lambda *_: None)
        self.assertEqual(b.watchers, 0)
        self.assertFalse(b.frame_sinks)

    def test_status_says_when_an_idle_browser_closes(self):
        b = browsers.Browser("x")
        b.alive = True
        b.used = clock.now() - 120
        browsers._browsers["x"] = b
        self.addCleanup(browsers._browsers.pop, "x", None)
        row = browsers.status()["x"]
        self.assertAlmostEqual(row["closes_in"], browsers.IDLE_SECONDS - 120, delta=2)
        b.watchers = 1
        self.assertIsNone(browsers.status()["x"]["closes_in"])


class Route(test_voice.Routes):
    def test_handoff_reason_and_return_are_kept_with_the_window_owner(self):
        self.agent("job-search")
        self.agent("other")
        path = "/api/agents/job-search/handoff"

        def request(method, headers, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request(method, path, body=body, headers=headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        owner = {"X-Platform-Agent": "job-search"}
        other = {"X-Platform-Agent": "other"}
        console = {"X-Forwarded-For": "fd7a:115c:a1e0::2"}
        body = json.dumps({"reason": "Approve sign-in"})
        self.assertEqual(request("POST", other, body)[0], 403)
        self.assertEqual(request("POST", owner, body)[0], 200)
        self.assertEqual(request("GET", other)[0], 403)
        self.assertEqual(request("DELETE", owner)[0], 403)
        self.assertEqual(request("GET", console)[1]["handoff"]["reason"], "Approve sign-in")
        self.assertEqual(request("DELETE", console)[0], 200)

    def test_browser_live_view_requires_the_console(self):
        headers = {"Upgrade": "websocket", "Connection": "Upgrade",
                   "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}
        for client, expected in (({}, 403),
                                 ({"X-Platform-Agent": "job-search"}, 403),
                                 ({"X-Forwarded-For": "fd7a:115c:a1e0::2"}, 404)):
            with self.subTest(client=client):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                try:
                    scheme = "https" if "X-Forwarded-For" in client else "http"
                    origin = f"{scheme}://127.0.0.1:{self.port}"
                    conn.request("GET", "/ws/browser/missing", headers={**headers, **client, "Origin": origin})
                    reply = conn.getresponse()
                    reply.read()
                    self.assertEqual(reply.status, expected)
                finally:
                    conn.close()

    def test_browser_actions_require_the_window_owner(self):
        from unittest.mock import patch

        self.agent("job-search")
        self.agent("other")
        with patch.object(browsers, "run", return_value={"title": "Test"}) as run:
            for caller, expected in (("job-search", 200), ("other", 403), ("", 403)):
                with self.subTest(caller=caller):
                    conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                    try:
                        conn.request("POST", "/api/browser/job-search/snapshot", body="{}",
                                     headers={"X-Platform-Agent": caller})
                        reply = conn.getresponse()
                        reply.read()
                        self.assertEqual(reply.status, expected)
                    finally:
                        conn.close()
            run.assert_called_once_with("job-search", "snapshot", {})

    def test_a_request_through_the_tailnet_proxy_cannot_drive_a_browser(self):
        self.agent("job-search") if hasattr(self, "agent") else None
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/browser/job-search/snapshot", body="{}",
                     headers={"Content-Type": "application/json", "X-Forwarded-For": "fd7a:115c:a1e0::2"})
        reply = conn.getresponse()
        reply.read()
        conn.close()
        self.assertEqual(reply.status, 403)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(REAL, "needs Xvfb and Chrome")
class OneChromePerSide(Case):
    """Every agent shares one Chrome and its sign-ins, in windows of its own."""

    def setUp(self):
        super().setUp()
        self.addCleanup(browsers.close_all)
        self.agent("pa")
        self.agent("js")

    def cookie(self, agent, set_to=None):
        b = browsers.get(agent)
        if set_to:
            b.page("Network.enable")
            b.page("Network.setCookie", {"name": "who", "value": set_to, "domain": "example.com", "path": "/"})
        got = b.page("Network.getCookies", {"urls": ["https://example.com/"]})["cookies"]
        return next((c["value"] for c in got if c["name"] == "who"), None)

    def test_one_side_shares_one_chrome_and_its_cookies(self):
        self.cookie("pa", set_to="owner")
        self.assertIs(browsers.get("pa").chrome, browsers.get("js").chrome)
        self.assertEqual(self.cookie("js"), "owner")

    def test_an_agent_sees_only_its_own_tabs(self):
        browsers.run("pa", "open", {"url": PAGE})
        browsers.run("js", "open", {"url": "about:blank"})
        titles = [t["title"] for t in browsers.run("js", "tabs", {})["tabs"]]
        self.assertNotIn("Login test", titles)
        self.assertEqual(len(browsers.run("pa", "tabs", {})["tabs"]), 1)

    def test_closing_one_agent_leaves_the_others_page(self):
        browsers.run("pa", "open", {"url": PAGE})
        browsers.run("js", "open", {"url": "about:blank"})
        browsers.close("js")
        self.assertEqual(browsers.run("pa", "snapshot", {})["title"], "Login test")


@unittest.skipUnless(REAL, "needs Xvfb and Chrome")
class FollowsNewWindows(Case):
    def setUp(self):
        super().setUp()
        self.addCleanup(browsers.close_all)
        self.agent("pa")

    def test_a_window_the_page_opens_becomes_the_one_in_use(self):
        browsers.run("pa", "open", {"url": PAGE})
        b = browsers.get("pa")
        b.page("Runtime.evaluate", {"expression": "const w = window.open('about:blank'); w.document.title = 'second'", "userGesture": True})
        # Look until the new window is the one in use, for up to 5 s, rather than a fixed 1.5 s.
        for _ in range(50):
            title = browsers.run("pa", "snapshot", {})["title"]
            if title == "second":
                break
            time.sleep(0.1)
        self.assertEqual(title, "second")


@unittest.skipUnless(REAL, "needs Xvfb and Chrome")
class TypesLikeAPerson(Case):
    def setUp(self):
        super().setUp()
        self.addCleanup(browsers.close_all)
        self.agent("pa")

    def test_every_character_is_a_key_press_the_page_can_hear(self):
        page = "data:text/html," + urllib.parse.quote(
            "<title>keys</title><input id=f><script>window.keys=0;"
            "document.getElementById('f').addEventListener('keydown',()=>window.keys++)</script>")
        browsers.run("pa", "open", {"url": page})
        b = browsers.get("pa")
        b.page("Runtime.evaluate", {"expression": "document.getElementById('f').focus()"})
        browsers.run("pa", "type", {"text": "Hi there 42"})
        got = b.page("Runtime.evaluate", {"expression": "[document.getElementById('f').value, window.keys]",
                                          "returnByValue": True})["result"]["value"]
        self.assertEqual(got, ["Hi there 42", 11])


class OpenAddress(Case):
    def test_a_local_page_stays_in_the_agents_own_folder(self):
        from pathlib import Path

        rec = self.agent("tester")
        home = Path(rec["cwd"])
        own = home / "test page.html"
        own.touch()
        other = self.dir / "other.html"
        other.touch()
        link = home / "link.html"
        link.symlink_to(other)
        address = own.as_uri() + "?scene=1#top"
        self.assertEqual(browsers._open_url(rec["id"], address), address)
        for file in (other, link):
            with self.assertRaises(PermissionError):
                browsers._open_url(rec["id"], file.as_uri())
        with self.assertRaises(ValueError):
            browsers._open_url(rec["id"], "javascript:")
        self.assertEqual(browsers._open_url(rec["id"], "example.com"), "https://example.com")


class UploadPath(Case):
    def test_only_files_in_the_agents_own_folder(self):
        from commandcenter import browsers
        rec = self.agent("scout")
        mine = os.path.join(rec["cwd"], "resume.pdf")
        open(mine, "wb").write(b"%PDF")
        self.assertEqual(browsers.upload_path("scout", "resume.pdf"), os.path.realpath(mine))
        other = self.dir / "secret.env"
        other.write_text("x")
        with self.assertRaises(PermissionError):
            browsers.upload_path("scout", str(other))
        with self.assertRaises(PermissionError):
            browsers.upload_path("scout", "../secret.env")


class MovedHouse(Case):
    def test_an_agent_that_moved_house_loses_its_windows_on_the_old_side(self):
        """9 Nov 2026: an agent moved to the ergo-work kept acting in the personal Chrome."""
        closed = []

        class FakeChrome:
            side, alive = "personal", True

        class FakeBrowser:
            alive, chrome = True, FakeChrome()

            def close(self):
                closed.append(True)
        browsers._browsers["researcher"] = FakeBrowser()
        self.addCleanup(browsers._browsers.pop, "researcher", None)
        real = browsers._side
        browsers._side = lambda agent_id: "work"
        self.addCleanup(setattr, browsers, "_side", real)
        self.assertIsNone(browsers.get("researcher", start=False))
        self.assertEqual(closed, [True])
        self.assertNotIn("researcher", browsers._browsers)


class LastTabClosed(Case):
    def test_the_next_call_opens_a_fresh_window(self):
        """9 Nov 2026: once an agent's last tab closed, every browser call failed until it idled shut."""
        c = browsers.Chrome("personal")
        c.alive = True

        def send(method, params=None, session=None, timeout=None):
            return {"Target.createTarget": {"targetId": "t2"},
                    "Target.attachToTarget": {"sessionId": "s2"}}.get(method, {})
        c.send = send
        b = browsers.Browser("pa", c)
        b.alive, b.sessions, b.active = True, {"t1": "s1"}, "t1"
        c.agents["pa"], c.owners["t1"] = b, "pa"
        browsers._browsers["pa"] = b
        self.addCleanup(browsers._browsers.pop, "pa", None)
        real = browsers._side
        browsers._side = lambda agent_id: "personal"
        self.addCleanup(setattr, browsers, "_side", real)
        c._got({"method": "Target.targetDestroyed", "params": {"targetId": "t1"}})
        self.assertIs(browsers.get("pa"), b)
        self.assertEqual((b.active, b.sessions), ("t2", {"t2": "s2"}))

    def test_a_live_view_moves_to_the_fresh_window(self):
        """9 Nov 2026: the fresh window after the last tab closed was never streamed, so the
        Browser tab he watched froze on the closed page."""
        c = browsers.Chrome("personal")
        c.alive = True
        sent = []

        def send(method, params=None, session=None, timeout=None):
            sent.append((method, session))
            return {"Target.createTarget": {"targetId": "t2"},
                    "Target.attachToTarget": {"sessionId": "s2"},
                    "Page.captureScreenshot": {"data": "jpeg"}}.get(method, {})
        c.send = send
        c.send_nowait = lambda method, params=None, session=None: sent.append((method, session))
        b = browsers.Browser("pa", c)
        frames = []
        b.alive, b.sessions, b.active = True, {"t1": "s1"}, "t1"
        b.watchers, b.frame_sinks = 1, {lambda data, meta: frames.append(data)}
        c.agents["pa"], c.owners["t1"] = b, "pa"
        browsers._browsers["pa"] = b
        self.addCleanup(browsers._browsers.pop, "pa", None)
        real = browsers._side
        browsers._side = lambda agent_id: "personal"
        self.addCleanup(setattr, browsers, "_side", real)
        c._got({"method": "Target.targetDestroyed", "params": {"targetId": "t1"}})
        self.assertIs(browsers.get("pa"), b)
        self.assertIn(("Page.startScreencast", "s2"), sent)
        self.assertEqual(frames, ["jpeg"])


class OneChromeAtATime(Case):
    def test_a_start_waits_for_the_old_chrome_to_be_gone(self):
        """9 Nov 2026: the idle reaper dropped a closing Chrome from the list, and the next action
        started a new one on the same profile while the old one still ran."""
        seen = []

        class Closing:
            def poll(self):
                return 0 if seen else None

            def wait(self, timeout=None):
                seen.append("old gone")

        class Stop(Exception):
            pass

        def display(d):
            seen.append("new starts")
            raise Stop
        browsers._procs["personal"] = Closing()
        self.addCleanup(browsers._procs.pop, "personal", None)
        real = browsers._ensure_display
        browsers._ensure_display = display
        self.addCleanup(setattr, browsers, "_ensure_display", real)
        with self.assertRaises(Stop):
            browsers.Chrome("personal").start()
        self.assertEqual(seen, ["old gone", "new starts"])

    def test_the_screen_stream_does_not_wait_while_the_desktop_waits_for_an_old_chrome(self):
        """9 Nov 2026: keep_open waited for the old Chrome under the browser lock, and touch(),
        called for every chunk of the screen stream, waited behind it. The Desktop tab froze."""
        import threading
        gone, waiting = threading.Event(), threading.Event()

        class Closing:
            def poll(self):
                return 0 if gone.is_set() else None

            def wait(self, timeout=None):
                waiting.set()
                gone.wait(5)

        def display(d):
            raise RuntimeError("no screen in a test")
        browsers._procs["personal"] = Closing()
        self.addCleanup(browsers._procs.pop, "personal", None)
        for name, value in (("_ensure_display", display), ("_chromes", {})):
            self.addCleanup(setattr, browsers, name, getattr(browsers, name))
            setattr(browsers, name, value)
        t = threading.Thread(target=browsers.keep_open, args=("personal",), daemon=True)
        t.start()
        self.assertTrue(waiting.wait(5))
        stamped = threading.Thread(target=browsers.touch, args=("personal",), daemon=True)
        stamped.start()
        stamped.join(1)
        self.assertFalse(stamped.is_alive())
        gone.set()
        t.join(5)

    def test_desktop_starts_and_touches_only_its_side(self):
        from unittest.mock import Mock, patch

        for side, other in (("personal", "work"), ("work", "personal")):
            existing = Mock(used=1)
            with (patch.object(browsers, "_chromes", {other: existing}),
                  patch.object(browsers, "_old_chrome_gone") as wait,
                  patch.object(browsers, "Chrome") as chrome,
                  patch.object(browsers.clock, "now", side_effect=(10, 20))):
                browsers.keep_open(side)
                wait.assert_called_once_with(side)
                chrome.assert_called_once_with(side)
                chrome.return_value.start.assert_called_once_with()
                browsers.touch(side)
                self.assertEqual(chrome.return_value.used, 20)
                self.assertEqual(existing.used, 1)

    def test_page_stream_cannot_start_a_browser_after_its_agent_changes_side(self):
        from unittest.mock import patch

        with (patch.object(browsers, "_side", return_value="work"),
              patch.object(browsers, "_old_chrome_gone") as wait,
              patch.object(browsers, "Chrome") as chrome):
            with self.assertRaisesRegex(PermissionError, "moved to the other side"):
                browsers.watch("moved", lambda *_: None, expected_side="personal")
            wait.assert_called_once_with("personal")
            chrome.assert_not_called()


class LiveViewSide(Case):
    def test_the_everyday_view_opens_a_registered_agents_live_view(self):
        # 23 Nov 2026: Researcher's live view said Disconnected. No view named was read as personal.
        from commandcenter import server
        (self.dir / "ergo-work").mkdir(parents=True, exist_ok=True)
        rec = registry.create(name="researcher", cwd=str(self.dir / "ergo-work" / "researcher"))
        self.assertEqual(server.Handler.desktop_side(rec["id"], ""), "personal")
        self.assertIsNone(server.Handler.desktop_side(rec["id"], "work"))
        self.assertEqual(server.Handler.desktop_side(rec["id"], "personal"), "personal")
