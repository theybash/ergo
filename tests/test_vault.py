"""The logins: a vault per side with its key in the TPM, and the one door to a page."""

import http.server
import os
import shutil
import threading
import unittest
import urllib.parse

from commandcenter import browsers, vault
from tests.harness import Case

REAL = all(shutil.which(b) for b in ("keepassxc-cli", "tpm2_createprimary", "Xvfb", "google-chrome"))


class Code(unittest.TestCase):
    def test_the_authenticator_code_matches_the_standard(self):
        # RFC 6238, SHA-1, the 20 byte test key, T = 59 s.
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(vault.code(secret, at=59, digits=8), "94287082")


class Side(unittest.TestCase):
    def test_there_is_one_side_whatever_the_folder(self):
        self.assertEqual(vault.side_of({"cwd": "/home/user/work/globex"}), vault.SIDE)
        self.assertEqual(vault.side_of({"cwd": "/home/user/ergo/job-search"}), vault.SIDE)


class LoginPage(http.server.BaseHTTPRequestHandler):
    posted = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = (b"<title>Sign in</title><form method=post action=/login>"
                b"<input type=email name=email><input type=password name=pw><button>Go</button></form>")
        if self.path.startswith("/home"):
            body = b"<title>Welcome</title><h1>Signed in</h1>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        LoginPage.posted.append(urllib.parse.parse_qs(self.rfile.read(n).decode()))
        self.send_response(303)
        self.send_header("Location", "/home")
        self.end_headers()


@unittest.skipUnless(REAL, "needs KeePassXC, tpm2-tools, Xvfb and Chrome")
class RealLogin(Case):
    def setUp(self):
        super().setUp()
        vault._keys.clear()
        self.addCleanup(vault._keys.clear)
        self.addCleanup(browsers.close_all)
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), LoginPage)
        threading.Thread(target=self.site.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(self.site.shutdown)
        self.port = self.site.server_address[1]
        LoginPage.posted = []
        self.agent("job-search")

    def save(self, url):
        return vault.add({"agent": "job-search", "title": "Test", "url": url,
                          "username": "me@example.com", "password": "s3cret-pw"})

    def test_a_login_is_saved_listed_without_secrets_and_typed_only_by_the_daemon(self):
        self.save(f"http://127.0.0.1:{self.port}/")
        rows = vault.listing("personal")
        self.assertEqual(rows, [{"agent": "job-search", "title": "Test", "url": f"http://127.0.0.1:{self.port}/"}])
        got = vault.login("job-search", "Test")
        self.assertEqual(got["title"], "Welcome")
        self.assertNotIn("s3cret-pw", repr(got))
        self.assertEqual(LoginPage.posted[0]["pw"], ["s3cret-pw"])
        self.assertEqual(LoginPage.posted[0]["email"], ["me@example.com"])
        # The key file is never left on disk.
        base = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}") + "/ergo-vault"
        self.assertEqual([p for p in os.listdir(base)] if os.path.isdir(base) else [], [])

    def test_a_page_on_another_site_gets_nothing_typed(self):
        # Saved for localhost, while the page lives on 127.0.0.1: a different site by its address.
        self.save(f"http://localhost:{self.port}/")
        b = browsers.get("job-search")
        b.page("Page.navigate", {"url": f"http://127.0.0.1:{self.port}/"})
        # The login goes to the saved address first, which is the right site, so to test the refusal
        # the saved site must be unreachable from here: point it at a port nobody serves.
        vault.remove({"agent": "job-search", "title": "Test"})
        vault.add({"agent": "job-search", "title": "Elsewhere", "url": "http://localhost:1/",
                   "username": "u", "password": "p"})
        with self.assertRaises(RuntimeError):
            vault.login("job-search", "Elsewhere")
        self.assertEqual(LoginPage.posted, [])

    def test_another_agent_cannot_use_the_login(self):
        self.save(f"http://127.0.0.1:{self.port}/")
        self.agent("personal-assistant")
        with self.assertRaises(RuntimeError):
            vault.login("personal-assistant", "Test")


class VaultRoute(Case):
    def test_an_agent_on_the_laptop_cannot_change_the_logins(self):
        from tests import test_voice  # noqa: F401
        import http.client, json
        from http.server import ThreadingHTTPServer
        from commandcenter import server
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(httpd.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.request("POST", "/api/vault", body=json.dumps({"agent": "x"}),
                     headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        reply.read()
        self.assertEqual(reply.status, 403)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(REAL, "needs KeePassXC, tpm2-tools, Xvfb and Chrome")
class SaveWhatHeTyped(Case):
    """A login the owner types while he has the page is offered for the vault, and nothing else is."""

    def setUp(self):
        super().setUp()
        vault._keys.clear()
        self.addCleanup(vault._keys.clear)
        self.addCleanup(browsers.close_all)
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), LoginPage)
        threading.Thread(target=self.site.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(self.site.shutdown)
        self.port = self.site.server_address[1]
        self.agent("job-search")
        self.told = []

    def type_and_submit(self, user, pw):
        b = browsers._browsers["job-search"]
        b.page("Runtime.evaluate", {"expression":
            f"document.querySelector('input[type=email]').value={user!r};"
            f"document.querySelector('input[type=password]').value={pw!r};"
            "document.querySelector('button').click()"})
        # The form is caught as it is sent, before the page leaves, so the page landing is enough.
        import time
        for _ in range(100):
            try:
                href = b.page("Runtime.evaluate", {"expression": "location.href",
                                                   "returnByValue": True})["result"].get("value") or ""
            except browsers.Gone:
                raise
            except RuntimeError as exc:
                # Chrome can refuse while the old page goes away. Look again, but a Chrome
                # that stopped answering fails now, not after 100 waits.
                if "did not answer" in str(exc):
                    raise
                href = ""
            if href.endswith("/home"):
                break
            time.sleep(0.05)
        time.sleep(0.1)

    def open(self):
        browsers.run("job-search", "open", {"url": f"http://127.0.0.1:{self.port}/"})
        b = browsers._browsers["job-search"]
        b.event_sinks.add(self.told.append)
        return b

    def test_a_login_he_types_is_offered_and_saved_when_he_says_yes(self):
        self.open()
        browsers.control("job-search", True)
        self.type_and_submit("me@example.com", "typed-by-hand")
        self.assertEqual(self.told[-1], {"t": "save_login", "site": "127.0.0.1", "user": "me@example.com"})
        self.assertNotIn("typed-by-hand", repr(self.told))
        got = browsers.answer_offer("job-search", True)
        self.assertEqual(got, {"saved": True, "title": "127.0.0.1", "user": "me@example.com"})
        self.assertEqual([r["agent"] for r in vault.listing("personal")], ["job-search"])
        # And it works: the daemon signs in with it, typing what he typed.
        browsers.control("job-search", False)
        LoginPage.posted = []
        browsers.run("job-search", "open", {"url": f"http://127.0.0.1:{self.port}/"})
        got = vault.login("job-search", "127.0.0.1")
        self.assertTrue(LoginPage.posted, got)
        self.assertEqual(LoginPage.posted[0]["pw"], ["typed-by-hand"])

    def test_a_two_step_login_pairs_the_user_name_with_the_password(self):
        b = self.open()
        browsers.control("job-search", True)
        browsers._captured(b, {"origin": f"http://127.0.0.1:{self.port}", "user": "first@example.org", "pw": ""})
        browsers._captured(b, {"origin": f"http://127.0.0.1:{self.port}", "user": "", "pw": "second-step"})
        self.assertEqual(self.told[-1]["user"], "first@example.org")

    def test_a_page_cannot_claim_another_site_for_a_login(self):
        """9 Nov 2026: the page's own script named the site, so it could say accounts.google.com."""
        b = self.open()
        browsers.control("job-search", True)
        b.page("Runtime.evaluate", {"expression": "window.__ergoLogin(JSON.stringify({origin:"
               "'https://accounts.google.com',user:'me@example.com',pw:'from-the-page'}))"})
        for _ in range(40):
            if self.told:
                break
            time.sleep(0.05)
        self.assertEqual(self.told[-1]["site"], "127.0.0.1")

    def test_a_form_the_agent_fills_is_never_offered(self):
        self.open()
        self.type_and_submit("me@example.com", "agent-typed")
        self.assertEqual(self.told, [])
        self.assertEqual(browsers.answer_offer("job-search", True), {"saved": False})
        self.assertEqual(vault.listing("personal"), [])

    def test_not_now_forgets_it(self):
        self.open()
        browsers.control("job-search", True)
        self.type_and_submit("me@example.com", "typed-by-hand")
        self.assertEqual(browsers.answer_offer("job-search", False), {"saved": False})
        self.assertEqual(browsers.answer_offer("job-search", True), {"saved": False})
        self.assertEqual(vault.listing("personal"), [])


class TwoStepLogin(unittest.TestCase):
    def test_snapshot_hides_a_vault_field_when_the_page_shows_it_as_text(self):
        from unittest.mock import patch

        b = browsers.Browser("job-search")
        b.active = "tab"
        b.sessions["tab"] = "session"
        box = {"role": {"value": "textbox"}, "name": {"value": "Passphrase"},
               "value": {"value": "test-only"}, "backendDOMNodeId": 1}
        with (patch.object(b, "send", return_value={"node": {"backendNodeId": 1}}),
              patch.object(b, "page", side_effect=[{"nodes": [box]},
                                                  {"result": {"value": ["https://example.com", "Test"]}}])):
            b.protect_field("object")
            self.assertIn('value="(hidden)"', b.snapshot()["elements"])

    def test_an_empty_user_name_field_on_the_password_page_gets_the_user_name(self):
        """9 Nov 2026: the password page skipped the user name even when its field was empty. The
        page only reports a user name field when it is empty, so it is typed again."""
        got, typed = self.login_through([{"user": True}, {"pw": True, "user": True}, {}])
        self.assertEqual(got["filled"], ["user", "password"])
        self.assertEqual(typed, ["me@example.com", "me@example.com", "pw"])

    def test_the_same_login_challenge_does_not_repeat_the_saved_password(self):
        got, typed = self.login_through([{"pw": True}, {"pw": True}],
                                       landing=["https://example.com/", "", True])
        self.assertEqual(typed, ["pw"])
        self.assertEqual(got["filled"], ["password"])
        self.assertTrue(got["still_asking_for_a_password"])

    def test_the_page_after_the_password_gets_no_user_name(self):
        """9 Nov 2026: after a one-page login, a bank's dashboard with an empty "Member ID" box
        got the user name typed into it, and Enter pressed."""
        got, typed = self.login_through([{"pw": True, "user": True}, {"user": True}, {}])
        self.assertEqual(got["filled"], ["password"])
        self.assertEqual(typed, ["me@example.com", "pw"])

    def test_the_agent_cannot_move_the_page_while_a_login_is_typed(self):
        """9 Nov 2026 audit: while the daemon typed a password, the agent could switch tabs or open
        another page, and the rest of the password went to another site."""
        self.addCleanup(setattr, browsers, "STEP_WAIT", getattr(browsers, "STEP_WAIT", None))
        browsers.STEP_WAIT = 0.2
        refused = []

        def meanwhile():
            try:
                browsers.run("job-search", "tabs", {})
            except RuntimeError as exc:
                refused.append(str(exc))
        got, typed = self.login_through([{"pw": True}, {}], on_type=meanwhile)
        self.assertEqual(typed, ["pw"])
        self.assertIn("a login is being typed", " ".join(refused))

    def test_the_login_receipt_omits_a_secret_in_browser_metadata(self):
        got, typed = self.login_through([{"pw": True}, {}],
                                       landing=["https://example.com/%70%77", "Form pw", False])
        self.assertEqual(typed, ["pw"])
        self.assertEqual((got["url"], got["title"]), ("", ""))

    def login_through(self, fields, on_type=None, landing=None):
        typed = []
        pages = iter(fields)

        class Page:
            control, refs, ref_page = False, {}, None

            def page(self, method, params=None, timeout=None):
                expr = (params or {}).get("expression") or ""
                if expr == vault.FIELDS:
                    return {"result": {"value": next(pages)}}
                if expr.startswith("document.querySelector("):
                    return {"result": {"objectId": expr}}
                if expr == "location.href":
                    return {"result": {"value": "https://example.com/login"}}
                return {"result": {"value": landing or ["https://example.com/", "", False]}}

            def protect_field(self, object_id):
                pass

            def type_text(self, text):
                if on_type:
                    t = threading.Thread(target=on_type)
                    t.start()
                    t.join()
                typed.append(text)

            def mine(self):
                return []

            def key(self, combo):
                pass

            def wait_load(self, since, timeout=None):
                return True
        fake = {"url": "https://example.com/login", "user": "me@example.com", "password": "pw",
                "totp": ""}
        for mod, name, value in ((vault, "_secret", lambda agent, title: fake),
                                 (browsers, "get", lambda agent, start=True: Page()),
                                 (vault.time, "sleep", lambda s: None)):
            self.addCleanup(setattr, mod, name, getattr(mod, name))
            setattr(mod, name, value)
        return vault.login("job-search", "Test"), typed
