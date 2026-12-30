"""Real browser against a local fake site. Set SAFEREACH_TEST_BROWSER to use a specific browser file."""

import http.server
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from safereach import engine
from safereach.browser import Browser
from safereach.errors import ReachError
from safereach.sites import linkedin, reddit, x

try:
    EXE = os.environ.get("SAFEREACH_TEST_BROWSER") or engine.executable("chrome")
except ReachError:
    EXE = None

X_SCRIPT = 'queryId:"LIVE",operationName:"SearchTimeline",metadata:{featureSwitches:["payments_enabled"]}'
JOB = '<h1>Dev</h1><a href="/company/co">Co</a><div id="job-details">About the job Write code.</div>'


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []

    def _send(self, body, kind="application/json"):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer(self):
        host, path = self.headers["Host"].split(":")[0], self.path.split("?")[0]
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        self.seen.append((host, self.command, self.path, dict(self.headers), body))
        if path == "/search.json":
            self._send({"data": {"children": [{"kind": "t3", "data": {"id": "p1", "title": "Hello"}}]}})
        elif path.endswith("/new.json"):
            self.send_response(302)
            self.send_header("Location", "https://other.reddit.com/stolen")
            self.end_headers()
        elif path.endswith(".js"):
            self._send(X_SCRIPT, "text/javascript")
        elif path.endswith("/SearchTimeline"):
            self._send({"data": {"search_by_raw_query": {"search_timeline": {"timeline": {"instructions": [
                {"tweet_results": {"result": {"rest_id": "5", "legacy": {"full_text": "hi"}}}}]}}}}})
        elif path.endswith("JobCards"):
            self._send({"elements": []})
        elif path.startswith("/jobs/view/"):
            self._send(JOB, "text/html")
        else:  # a hostile page: it replaces fetch() in its own world
            self._send("<script>window.fetch = () => { throw 1 }</script>"
                       "<script src='https://abs.twimg.com/responsive-web/client-web/main.1.js' crossorigin></script>",
                       "text/html")

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@unittest.skipUnless(EXE and shutil.which("openssl"), "needs a browser and openssl")
class RealBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.certs = tempfile.TemporaryDirectory()
        key, cert = (str(Path(cls.certs.name) / n) for n in ("k.pem", "c.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                        "-days", "2", "-subj", "/CN=test"], check=True, capture_output=True)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.certs.cleanup()

    def setUp(self):
        Handler.seen.clear()
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        change = mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp.name, "LOCALAPPDATA": tmp.name})
        change.start()
        self.addCleanup(change.stop)

    def browser(self, site, *, real_rules=False):
        name = os.environ.get("SAFEREACH_TEST_ENGINE", "chrome")
        args = engine.arguments(name, site)
        if not real_rules:
            args = [f"--host-resolver-rules=MAP * 127.0.0.1:{self.port}" if a.startswith("--host-resolver") else a
                    for a in args]
        extra = ["--ignore-certificate-errors"]  # tests only: the fake site has its own certificate
        if os.environ.get("SAFEREACH_TEST_NO_SANDBOX"):  # tests only: some containers cannot run the sandbox
            extra.append("--no-sandbox")
        return Browser(EXE, extra + args, site)

    def test_reddit_and_hostile_page(self):
        with self.browser("reddit") as browser:
            browser.open("/")
            self.assertEqual(reddit.search(browser, "a&b=c", 5)[0]["title"], "Hello")
            with self.assertRaises(ReachError) as caught:  # a redirect to a different host is not accepted
                reddit.subreddit(browser, "python", 5)
            self.assertIn(caught.exception.code, ("BLOCKED", "TIMEOUT"))
            count = len(Handler.seen)
            with self.assertRaises(ReachError):
                browser.fetch("POST", "/api/comment", body="x")
            self.assertEqual(len(Handler.seen), count)  # the write request did not go out
        self.assertIsNotNone(browser.process.poll())

    def test_x_session_stays_after_restart(self):
        with self.browser("x") as browser:
            browser.open("/home")
            with self.assertRaises(ReachError) as caught:
                x.search(browser, "a", 5)
            self.assertEqual(caught.exception.code, "NEED_LOGIN")
            browser.set_cookies({"auth_token": "TOKEN-VALUE-123", "ct0": "csrf1"}, ".x.com")
        with self.browser("x") as browser:
            browser.open("/home")
            self.assertEqual(x.search(browser, "a", 5)[0]["text"], "hi")
        request = next(r for r in Handler.seen if r[2].endswith("/LIVE/SearchTimeline"))
        self.assertEqual(request[3]["X-Csrf-Token"], "csrf1")
        self.assertIn("TOKEN-VALUE-123", request[3]["Cookie"])
        script = [r for r in Handler.seen if r[0] == "abs.twimg.com"]
        self.assertTrue(script)
        self.assertFalse([r for r in script if "Cookie" in r[3]])  # the session goes to the site only

    def test_linkedin(self):
        with self.browser("linkedin") as browser:
            browser.set_cookies({"li_at": "a", "JSESSIONID": '"ajax:1"'}, ".linkedin.com")
            browser.open("/jobs/")
            self.assertEqual(linkedin.jobs(browser, "dev", 5), [])
            row = linkedin.read(browser, "42")[0]
        self.assertEqual((row["title"], row["company"], row["description"]), ("Dev", "Co", "Write code."))
        self.assertEqual(next(r for r in Handler.seen if "JobCards" in r[2])[3]["csrf-token"], "ajax:1")

    def test_host_list_stops_other_hosts(self):
        with self.browser("reddit", real_rules=True) as browser:
            for host in (f"localhost:{self.port}", f"127.0.0.1:{self.port}"):
                browser.origin = f"https://{host}"
                with self.assertRaises(ReachError) as caught:
                    browser.open("/")
                self.assertIn("NAME_NOT_RESOLVED", caught.exception.message)
        self.assertEqual(Handler.seen, [])


if __name__ == "__main__":
    unittest.main()
