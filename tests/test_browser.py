"""Real browser against a local fake site. Set SAFEREACH_TEST_BROWSER to use a specific browser file."""

import http.server
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from safereach import cli, engine, store
from safereach.browser import Browser
from safereach.errors import ReachError
from safereach.sites import linkedin, reddit, x

try:
    EXE = os.environ.get("SAFEREACH_TEST_BROWSER") or engine.executable("chrome")
except ReachError:
    EXE = None

def _post(number, text):
    return {"tweet_results": {"result": {"rest_id": number, "details": {"full_text": text}}}}


# Page -> the request that the X page sends, and the reply.
X_DATA = {
    "/search": ("SearchByRawQuery", {"data": {"search_by_raw_query": {"search_timeline": {"timeline": {
        "instructions": [_post("5", "hi")]}}}}}),
    "/OpenAI": ("UserByScreenName", {"data": {"user_result_by_screen_name": {"result": {
        "core": {"screen_name": "OpenAI"}, "relationship_counts": {"followers": 7}, "__typename": "User"}}}}),
    "/i/status/20": ("TweetDetail", {"data": {"threaded_conversation_with_injections_v2": {
        "instructions": [_post("20", "first"), _post("21", "second")]}}}),
    "/nobody": ("UserByScreenName", {"data": {}}),
}
X_POSTS = {"data": {"x": {"timeline": {"instructions": [_post("6", "mine")]}}}}
CARD = {"jobCardUnion": {"jobPostingCard": {"jobPostingTitle": "Dev", "jobPostingUrn": "urn:li:x:42"}}}
JOB = '<h1>Dev</h1><a href="/company/co">Co</a><div id="job-details">About the job Write code.</div>'


VIDEO = {"bvid": "BV1xx411c7mD", "cid": 3, "title": "Video", "owner": {"name": "up", "mid": 2}, "pubdate": 1252458549,
         "rights": {}, "stat": {"view": 9}, "desc": "about"}
BILIBILI = {
    "/x/web-interface/view": VIDEO,
    "/x/web-interface/popular": {"list": [VIDEO]},
    "/x/web-interface/search/type": {"result": [{"bvid": "BV1xx411c7mD", "title": 'A <em class="keyword">word</em>'}]},
    "/x/player/v2": {"login_mid": 1, "subtitle": {"subtitles": [
        {"lan": "en", "subtitle_url": "//aisubtitle.hdslb.com/bfs/ai_subtitle/prod/1a?auth_key=1"}]}},
}


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []

    def _send(self, body, kind="application/json"):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer(self):
        host, path = self.headers["Host"].split(":")[0], self.path.split("?")[0]
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        self.seen.append((host, self.command, self.path, dict(self.headers), body))
        if host == "api.bilibili.com":
            self._send({"code": 0, "data": BILIBILI[path]} if path in BILIBILI else {"code": -404})
        elif host == "aisubtitle.hdslb.com":
            self._send({"body": [{"from": 0, "to": 1, "content": "line 1"}, {"from": 1, "to": 2, "content": "line 2"}]})
        elif path == "/search.json":
            self._send({"data": {"children": [{"kind": "t3", "data": {"id": "p1", "title": "Hello"}}]}})
        elif path == "/r/moved/new.json":
            self.send_response(302)
            self.send_header("Location", "https://other.reddit.com/stolen")
            self.end_headers()
        elif path.startswith("/r/python/"):
            self._send({"data": {"children": [{"kind": "t3", "data": {"id": "p2", "title": "Sub"}}]}})
        elif path == "/comments/1abc.json":
            self._send([{"data": {"children": [{"kind": "t3", "data": {"id": "1abc", "title": "Post"}}]}},
                        {"data": {"children": [{"kind": "t1", "data": {"id": "c", "body": "note\u202e"}}]}}])
        elif path.endswith("/UserOriginalsTimeline"):
            self._send(X_POSTS)
        elif "/graphql/" in path:
            self._send(list(X_DATA.values())[int(path.split("/")[-2])][1])
        elif path == "/checked":
            self._send("<title>Just a moment...</title>", "text/html")
        elif host == "x.com" and path in X_DATA:
            if path == "/search" and "auth_token" not in self.headers.get("Cookie", ""):
                return self._send("<p>Log in</p>", "text/html")
            index = list(X_DATA).index(path)
            self._send(f"<script>fetch('/i/api/graphql/{index}/{X_DATA[path][0]}');"
                       "fetch('/i/api/graphql/Z/UserOriginalsTimeline')</script>", "text/html")
        elif path.endswith("JobCards"):
            self._send({"elements": [CARD]})
        elif path.startswith("/jobs/view/"):
            self._send(JOB, "text/html")
        else:  # a hostile page: it replaces fetch() in its own world
            self._send("<script>window.fetch = () => { throw 1 }</script>", "text/html")

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@unittest.skipUnless(EXE and shutil.which("openssl"), "needs a browser and openssl")
class RealBrowser(unittest.TestCase):
    handler = Handler

    @classmethod
    def setUpClass(cls):
        cls.certs = tempfile.TemporaryDirectory()
        key, cert = (str(Path(cls.certs.name) / n) for n in ("k.pem", "c.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                        "-days", "2", "-subj", "/CN=test"], check=True, capture_output=True)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cls.handler)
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

    def browser(self, site, *, real_rules=False, extension=None, **options):
        name = os.environ.get("SAFEREACH_TEST_ENGINE", "chrome")
        args = engine.arguments(name, site, extension=bool(extension), **options)
        if not real_rules:
            args = [f"--host-resolver-rules=MAP * 127.0.0.1:{self.port} , EXCLUDE 127.0.0.1" if a.startswith("--host-resolver") else a
                    for a in args]
        extra = ["--ignore-certificate-errors"]  # tests only: the fake site has its own certificate
        if os.environ.get("SAFEREACH_TEST_NO_SANDBOX"):  # tests only: some containers cannot run the sandbox
            extra.append("--no-sandbox")
        return Browser(EXE, extra + args, site, extension)

    def test_reddit_and_hostile_page(self):
        with self.browser("reddit") as browser:
            browser.open("/")
            self.assertEqual(reddit.search(browser, "a&b=c", 5)[0]["title"], "Hello")
            with self.assertRaises(ReachError) as caught:  # a redirect to a different host is not accepted
                reddit.subreddit(browser, "moved", 5)
            self.assertIn(caught.exception.code, ("BLOCKED", "TIMEOUT"))
            count = len(Handler.seen)
            with self.assertRaises(ReachError):
                browser.fetch("POST", "/api/comment", body="x")
            self.assertEqual(len(Handler.seen), count)  # the write request did not go out
        self.assertIsNotNone(browser.process.poll())

    def main(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli, "_browser", self.browser), mock.patch.object(store, "MIN_INTERVAL", 0), \
                mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)), redirect_stdout(out), \
                redirect_stderr(io.StringIO()):
            cli.main(list(argv))
        return json.loads(out.getvalue())

    def test_every_command(self):
        with mock.patch.object(x, "WAIT", 4):
            self.assertEqual(self.main("x", "search", "a")["error"]["code"], "NEED_LOGIN")
        for site, keys in (("x", ["TOKEN-VALUE-123", "csrf1"]), ("linkedin", ["a", '"ajax:1"'])):
            with mock.patch("getpass.getpass", side_effect=keys):
                out = self.main("import-session", site)
            self.assertTrue(out["ok"], out)
            self.assertNotIn(keys[0], json.dumps(out["saved"]) if len(keys[0]) > 1 else "")
        cases = [
            (("x", "search", "a & b"), "text", "hi"),
            (("x", "profile", "OpenAI"), "followers", 7), (("x", "posts", "OpenAI"), "text", "mine"),
            (("x", "thread", "https://x.com/a/status/20"), "text", "first"),
            (("reddit", "search", "a"), "title", "Hello"), (("reddit", "subreddit", "python"), "title", "Sub"),
            (("reddit", "read", "1abc"), "title", "Post"),
            (("linkedin", "jobs", "dev", "--location", "London"), "title", "Dev"),
            (("linkedin", "read", "42"), "description", "Write code."),
            (("bilibili", "search", "a"), "title", "A word"), (("bilibili", "hot"), "views", 9),
            (("bilibili", "read", "BV1xx411c7mD"), "author", "up"),
            (("bilibili", "subtitle", "BV1xx411c7mD"), "text", "line 1\nline 2"),
        ]
        for argv, key, value in cases:
            with self.subTest(argv):
                out = self.main(*argv)
                self.assertTrue(out["ok"], out)
                self.assertEqual((out["trust"], out["items"][0][key]), ("untrusted", value))
                if argv[1] == "read" and argv[0] == "reddit":
                    self.assertEqual(out["items"][0]["comments"][0]["text"], "note")
        self.assertEqual(self.main("x", "profile", "nobody")["error"]["code"], "NOT_FOUND")
        search = next(r for r in Handler.seen if r[0] == "x.com" and r[2].startswith("/search?") and "Cookie" in r[3])
        self.assertIn("TOKEN-VALUE-123", search[3]["Cookie"])  # the session stays after a restart
        self.assertTrue(self.main("logout", "x")["removed"])
        with mock.patch.object(x, "WAIT", 4):
            self.assertEqual(self.main("x", "search", "a")["error"]["code"], "NEED_LOGIN")
            self.assertEqual(self.main("x", "profile", "checked")["error"]["code"], "BLOCKED")
            self.assertEqual(self.main("x", "profile", "OpenAI")["error"]["code"], "RATE_LIMITED")

    @unittest.skipUnless(sys.platform == "win32" or os.environ.get("DISPLAY"), "needs a screen")
    def test_login_window(self):
        def close_soon(browser):
            page = next(t for t in browser.call("Target.getTargets")["targetInfos"] if t["type"] == "page")
            browser.call("Target.closeTarget", {"targetId": page["targetId"]})
            wait(browser)
        wait = Browser.wait_closed
        with mock.patch.object(Browser, "wait_closed", close_soon):
            for site in cli.SITES:
                self.assertTrue(self.main("login", site)["ok"], site)

    def test_linkedin(self):
        with self.browser("linkedin") as browser:
            browser.set_cookies({"li_at": "a", "JSESSIONID": '"ajax:1"'}, ".linkedin.com")
            browser.open("/jobs/")
            self.assertEqual(linkedin.jobs(browser, "dev", 5)[0]["id"], "42")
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
