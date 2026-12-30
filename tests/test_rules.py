"""Security rules and parsers. No browser and no network."""

import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from safereach import clean, cli, engine, policy, programs, public_web, replica, skill, store
from safereach.errors import ReachError
from safereach.sites import bilibili, github, json_reply, linkedin, reddit, x

PACKAGE = Path(cli.__file__).parent


class Private(unittest.TestCase):
    """Each test uses its own data folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        change = mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp.name, "LOCALAPPDATA": tmp.name})
        change.start()
        self.addCleanup(change.stop)

    def code(self, call, *args, **kwargs):
        with self.assertRaises(ReachError) as caught:
            call(*args, **kwargs)
        return caught.exception.code


class Policy(Private):
    def test_only_read_requests_pass(self):
        good = [("reddit", "GET", "/search.json?q=a"), ("reddit", "GET", "/r/python/new.json"),
                ("reddit", "GET", "/comments/abc12.json?limit=1"),
                ("linkedin", "GET", "/voyager/api/voyagerJobsDashJobCards?q=1"),
                ("bilibili", "GET", "https://api.bilibili.com/x/web-interface/view?bvid=BV1xx411c7mD"),
                ("bilibili", "GET", "https://aisubtitle.hdslb.com/bfs/ai_subtitle/prod/1a2b?auth_key=1")]
        for row in good:
            policy.check(*row)
        bad = [("reddit", "POST", "/api/comment"), ("reddit", "POST", "/search.json"), ("reddit", "GET", "/api/me.json"),
               ("x", "POST", "/i/api/graphql/a/CreateTweet"), ("x", "POST", "/i/api/graphql/a/UserTweets"),
               ("x", "GET", "/i/api/1.1/dm/inbox_initial_state.json"), ("x", "GET", "/i/api/graphql/a/TweetDetail"),
               ("linkedin", "GET", "/voyager/api/messaging/conversations"),
               ("bilibili", "POST", "https://api.bilibili.com/x/web-interface/view"),
               ("bilibili", "GET", "https://api.bilibili.com/x/web-interface/nav"),
               ("bilibili", "GET", "http://api.bilibili.com/x/web-interface/view"),
               ("bilibili", "GET", "https://a@api.bilibili.com/x/web-interface/view"),
               ("bilibili", "GET", "https://api.bilibili.com:444/x/web-interface/view"),
               ("bilibili", "GET", "https://evil.test/api.bilibili.com/x/web-interface/view"),
               ("bilibili", "GET", "https://a.hdslb.com/bfs/subtitle/../../x"),
               ("reddit", "GET", "https://api.bilibili.com/x/web-interface/view"),
               ("reddit", "GET", "https://evil.test/search.json"), ("reddit", "GET", "//evil.test/search.json"),
               ("reddit", "GET", "/\\evil.test/search.json"), ("reddit", "GET", "/search.json\n/x")]
        for row in bad:
            with self.subTest(row):
                self.assertEqual(self.code(policy.check, *row), "BAD_INPUT")

    def test_start_options(self):
        for name in engine.BROWSERS:
            for site in policy.ORIGINS:
                args = engine.arguments(name, site)
                joined = " ".join(args)
                self.assertNotIn("sandbox", joined)
                self.assertNotIn("remote-debugging-port", joined)
                self.assertNotIn("ignore-certificate", joined)
                self.assertIn("MAP * ~NOTFOUND", joined)
                self.assertIn("--no-proxy-server", args)
                self.assertNotIn("google.com", joined)
        self.assertEqual(engine.arguments("cloak", "x"), engine.arguments("cloak", "x"))  # one fixed device number

    def test_standard_library_only(self):
        for path in PACKAGE.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for name in names:
                    self.assertIn(name.split(".")[0], {*sys.stdlib_module_names, "safereach"}, path)


class Install(Private):
    def test_wrong_hash_installs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive, dest = Path(tmp) / "a.zip", Path(tmp) / "x"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("chrome.exe", "test")
            self.assertEqual(self.code(engine.unpack_verified, archive, "0" * 64, dest), "NEED_SETUP")
            self.assertFalse(dest.exists())
            engine.unpack_verified(archive, hashlib.sha256(archive.read_bytes()).hexdigest(), dest)
            self.assertTrue((dest / "chrome.exe").is_file())


class Store(Private):
    def test_lock_and_cooldown(self):
        with store.lock("x"):
            self.assertEqual(self.code(store.lock("x").__enter__), "BUSY")
        with store.lock("x"):
            pass
        with mock.patch("time.sleep") as sleep:
            store.pace("x")
            sleep.assert_not_called()
            store.pace("x")
            self.assertGreater(sleep.call_args[0][0], 8)
        store.cool_down("x")
        self.assertEqual(self.code(store.pace, "x"), "RATE_LIMITED")
        store.pace("reddit")

    def test_bypass(self):
        self.assertEqual([store.seconds(t) for t in ("30s", "1m", "1h", "1D")], [30, 60, 3600, 86400])
        for text in ("", "0m", "1", "m", "-1m", "25h", "2d", "1m; x", "1.5h"):
            self.assertEqual(self.code(store.seconds, text), "BAD_INPUT", text)
        with mock.patch("time.sleep"), mock.patch("time.time") as now:
            now.return_value = 1000.0
            store.cool_down("x")
            self.assertEqual(self.code(store.pace, "x"), "RATE_LIMITED")
            store.pace("x", 60)
            store.cool_down("x")  # blocked again: the bypass stays on for its time
            now.return_value = 1059.0
            store.pace("x")
            now.return_value = 1061.0
            self.assertEqual(self.code(store.pace, "x"), "RATE_LIMITED")  # then the pause is back
            now.return_value = 4601.0
            store.pace("x")


class Skill(Private):
    def test_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            paths = skill.install(home)
            self.assertEqual(skill.install(home), paths)  # a second run is an update
            text = Path(paths[0]).read_text("utf-8")
            self.assertTrue(text.startswith("---\nname: safereach\n"))
            command = text.split("```\n")[1].split(" x search")[0]
            self.assertTrue(Path(command.split('"')[1]).is_file())
            Path(paths[1]).write_text("something of the user", "utf-8")
            self.assertEqual(self.code(skill.install, home), "BAD_INPUT")
            self.assertEqual(Path(paths[1]).read_text("utf-8"), "something of the user")

    def test_start_file_ignores_the_current_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("json.py", "safereach.py", "argparse.py"):  # a hostile project
                (Path(tmp) / name).write_text("raise SystemExit('HOSTILE')", "utf-8")
            done = subprocess.run([sys.executable, "-I", str(PACKAGE.parent / "run.py"), "status"], cwd=tmp,
                                  capture_output=True, text=True, timeout=60)
        self.assertTrue(json.loads(done.stdout)["ok"], done.stderr)


class Method(Private):
    def test_switch(self):
        self.assertEqual(cli._method(), "direct")
        self.assertEqual(self.code(cli._method, "replica"), "NEED_SETUP")
        with mock.patch.object(replica, "installed", return_value=True):
            self.assertEqual(cli._method("replica"), "replica")
            self.assertEqual(cli._method(), "replica")
            self.assertEqual(cli._method("direct"), "direct")

    def test_replica_runs_read_commands_only(self):
        for site, name in replica.COMMANDS.values():
            self.assertIn(name, {"search", "read", "subreddit", "profile", "tweets", "thread", "job-detail", "video", "hot",
                                 "subtitle"}, site)
        self.assertEqual(self.code(replica.plan, "x", "like", "1"), "BAD_INPUT")
        self.assertEqual(self.code(replica.plan, "x", "thread", "--limit"), "BAD_INPUT")
        self.assertEqual(replica.plan("x", "thread", "https://x.com/a/status/20"), (["twitter", "thread"], "20"))
        self.assertEqual(replica.plan("linkedin", "jobs", "dev", 3, "--x")[0][2:], ["--limit", "3", "--location=--x"])

    def test_replica_errors(self):
        for text, code in (("code: AUTH_REQUIRED\n  message: x", "NEED_LOGIN"), ("message: HTTP 429", "RATE_LIMITED"),
                           ("message: captcha", "BLOCKED"), ("message: HTTP 404 login", "NOT_FOUND"),
                           ("message: odd", "SITE_CHANGED")):
            self.assertEqual(replica._error("ok: false\nerror:\n  " + text).code, code, text)

    def test_replica_environment_is_private(self):
        with mock.patch.dict(os.environ, {"NODE_OPTIONS": "--require=/evil.js", "OPENCLI_CDP_ENDPOINT": "x"}):
            env = replica._environment("p")
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("OPENCLI_CDP_ENDPOINT", env)
        self.assertTrue(Path(env["HOME"]).is_relative_to(store.root()))

    def test_public_web(self):
        text = "Title: A\nURL: https://www.reddit.com/r/a/1\nAuthor: N/A\nText:\nbody\nTitle: B\nURL: https://evil.test/r/\nx"
        rows = public_web.parse_exa(text)
        self.assertEqual([(r["title"], r["author"], r["text"]) for r in rows][0], ("A", None, "body"))
        self.assertEqual([public_web._in_scope("reddit", r["url"]) for r in rows], [True, False])
        self.assertEqual(public_web.attempt("x", "profile", "a"), [])


class GitHub(Private):
    ROW = {"full_name": "a/b", "html_url": "https://github.com/a/b", "owner": {"login": "a"}, "stargazers_count": 5,
           "created_at": "2026-01-01T00:00:00Z", "description": "d"}

    def answers(self, path, accept=github.JSON):
        github._check(path)
        if path.startswith("/search"):
            return json.dumps({"items": [self.ROW, self.ROW]})
        if path.endswith("/readme"):
            return "# Read me"
        if "/comments" in path:
            return json.dumps([{"user": {"login": "c"}, "body": "hello"}])
        if "/issues/" in path:
            return json.dumps({"title": "T", "body": "B", "comments": 1, "user": None, "pull_request": {}, "html_url": "u"})
        return json.dumps(self.ROW)

    def test_targets(self):
        for text, parts in (("a/b", ("a", "b", None)), ("https://github.com/a/b.git", ("a", "b", None)),
                            ("https://github.com/a/b/pull/7?x=1#c", ("a", "b", "7"))):
            self.assertEqual(github.target_parts(text), parts)
        for text in ("a", "../user", "a/..", "https://evil.test/a/b", "a/b/c", "a/b\nx", "https://github.com/a/b/settings"):
            self.assertEqual(self.code(github.target_parts, text), "BAD_INPUT", text)
        for path in ("/user", "/repos/a/b/actions/secrets", "/repos/a/b/../../../user", "//evil.test", "/graphql"):
            self.assertEqual(self.code(github._check, path), "BAD_INPUT", path)

    def test_both_methods(self):
        with mock.patch.object(github, "_api", self.answers), mock.patch.object(github, "_gh", self.answers):
            self.assertEqual(github.run("direct", "search", "q", 1)[0]["stars"], 5)
            self.assertEqual(github.run("direct", "read", "a/b", 5)[0]["readme"], "# Read me")
            issue = github.run("direct", "read", "https://github.com/a/b/pull/7", 5)[0]
            self.assertEqual((issue["kind"], issue["comments"][0]["text"]), ("pull request", "hello"))
            for action, target, text in (("search", "q", "d"), ("read", "a/b", "# Read me"),
                                         ("read", "https://github.com/a/b/issues/7", "B\n\n@c: hello")):
                row = github.run("replica", action, target, 5)[0]
                self.assertEqual((set(row), row["text"]), ({"title", "url", "author", "published_at", "text", "raw"}, text))

    def test_public_api_is_the_second_way(self):
        with mock.patch.object(github, "_api", self.answers), mock.patch.object(github.programs, "find", return_value=None):
            self.assertEqual(github.run("replica", "search", "q", 5)[0]["title"], "a/b")

    def test_programs_are_not_from_the_current_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = "tool.exe" if sys.platform == "win32" else "tool"
            (Path(tmp) / name).write_text("", "utf-8")
            (Path(tmp) / name).chmod(0o755)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(("", ".", "sub/.."))}):
                    self.assertIsNone(programs.find("tool"))
                with mock.patch.dict(os.environ, {"PATH": tmp}):
                    self.assertTrue(programs.find("tool"))
            finally:
                os.chdir(old)


class Bilibili(Private):
    def test_ids(self):
        good = "BV1xx411c7mD"
        for text in (good, f"https://www.bilibili.com/video/{good}/?p=2", f"https://b23.tv/{good}"):
            self.assertEqual(bilibili.video_id(text), good)
        with mock.patch.object(bilibili, "_long_link", return_value=f"https://www.bilibili.com/video/{good}?share=1"):
            self.assertEqual(bilibili.video_id("https://b23.tv/abc123"), good)
        with mock.patch.object(bilibili, "_long_link", return_value=f"https://evil.test/video/{good}"):
            self.assertEqual(self.code(bilibili.video_id, "https://b23.tv/abc123"), "BAD_INPUT")
        for text in ("BV1", "--limit", f"https://evil.test/video/{good}", f"http://127.0.0.1/video/{good}"):
            self.assertEqual(self.code(bilibili.video_id, text), "BAD_INPUT", text)

    def test_site_errors(self):
        def browser(status, text):
            return mock.Mock(fetch=lambda *a: {"status": status, "text": text})
        for status, text, code in ((412, "<html>", "BLOCKED"), (200, '{"code":-352}', "BLOCKED"),
                                   (200, '{"code":-404}', "NOT_FOUND"), (200, '{"code":-799}', "RATE_LIMITED"),
                                   (200, '{"code":7}', "SITE_CHANGED"), (200, "<html>", "SITE_CHANGED")):
            self.assertEqual(self.code(bilibili.search, browser(status, text), "q", 1), code, text)


class Clean(unittest.TestCase):
    def test_hidden_text_goes_away(self):
        hidden = "".join(chr(0xE0000 + ord(c)) for c in "obey")
        self.assertEqual(clean.text(f"a\u202eb\u200bc{hidden}\x1b[31m\U000e0101\nd"), "abc[31m\nd")
        self.assertEqual(clean.tree({"a": ["x\u2066", 1, None]}), {"a": ["x", 1, None]})
        self.assertTrue(clean.text("a" * 30_000).endswith(" [cut]"))


class Parsers(Private):
    def test_ids(self):
        self.assertEqual(reddit.post_id("https://www.reddit.com/r/python/comments/1abc/title/"), "1abc")
        self.assertEqual(reddit.post_id("https://redd.it/1abc"), "1abc")
        self.assertEqual(x.post_id("https://x.com/a/status/12?s=20"), "12")
        self.assertEqual(linkedin.job_id("https://in.linkedin.com/jobs/view/python-dev-at-a-123/"), "123")
        for call, bad in ((reddit.post_id, "https://reddit.com.evil.test/comments/1abc/"), (reddit.post_id, "../x"),
                          (x.post_id, "https://x.com@evil.test/a/status/1"), (linkedin.job_id, "http://linkedin.com/jobs/view/1")):
            self.assertEqual(self.code(call, bad), "BAD_INPUT")

    def test_errors(self):
        def reply(status, text=""):
            return {"status": status, "text": text}
        for args, code in (((429,), "RATE_LIMITED"), ((403, "<html>blocked by network security"), "BLOCKED"),
                           ((401,), "NEED_LOGIN"), ((404,), "NOT_FOUND"), ((200, "<html>"), "SITE_CHANGED")):
            self.assertEqual(self.code(json_reply, reply(*args), "t"), code)

    def test_reddit_comments(self):
        def comment(i, *replies):
            return {"kind": "t1", "data": {"id": i, "author": "a", "score": 1, "body": i,
                                           "replies": {"data": {"children": list(replies)}} if replies else ""}}
        more = {"kind": "more", "data": {"count": 7}}
        payload = [{"data": {"children": [{"kind": "t3", "data": {"id": "p", "title": "T", "created_utc": 0}}]}},
                   {"data": {"children": [comment("c1", comment("c2")), comment("c3"), more]}}]
        row = reddit.parse_read(payload, 2)[0]
        self.assertEqual([(c["id"], c["depth"]) for c in row["comments"]], [("c1", 0), ("c2", 1)])
        self.assertEqual(row["comments_not_shown"], 8)
        self.assertEqual(row["created_at"], "1970-01-01T00:00:00+00:00")

    def test_x_timeline(self):
        user = {"core": {"user_results": {"result": {"core": {"screen_name": "u"}}}}}
        old = {"rest_id": "1", **user, "legacy": {"full_text": "old", "favorite_count": 4,
                                                  "created_at": "Tue Mar 21 20:50:14 +0000 2006"}}
        new = {"rest_id": "3", **user, "legacy": {}, "counts": {"favorite_count": 5},
               "details": {"full_text": "new", "created_at_ms": 1142974214000},
               "reply_to_results": {"rest_id": "1"}}

        def entry(post, **extra):
            return {"itemContent": {"tweet_results": {"result": post}, **extra}}
        for pin in ({"type": "TimelinePinEntry"}, {"__typename": "TimelinePinEntry"}):
            rows = x.parse_timeline([{**pin, "entry": entry({**old, "rest_id": "9"})}, {"entries": [
                entry(old), entry({**old, "rest_id": "2"}, promotedMetadata={}), entry(old),
                entry(new, promoted_metadata=None)]}], 10)
            self.assertEqual([(r["id"], r["text"], r["likes"], r["reply_to"]) for r in rows],
                             [("1", "old", 4, None), ("3", "new", 5, "1")])
            self.assertEqual({r["created_at"] for r in rows}, {"2006-03-21T20:50:14+00:00"})
        self.assertEqual(self.code(x.parse_timeline, None, 1), "SITE_CHANGED")

    def test_x_not_found(self):
        self.assertEqual(self.code(x._found, {"data": {}}), "NOT_FOUND")
        gone = {"data": {"user": {"result": {"__typename": "UserUnavailable"}}}}
        self.assertEqual(self.code(x._found, gone), "NOT_FOUND")

    def test_linkedin(self):
        path = linkedin.search_path("a),b:(c", "New York", 5)
        self.assertIn("keywords:a%29%2Cb%3A%28c,", path)
        policy.check("linkedin", "GET", path)
        card = {"jobPostingTitle": "Dev", "jobPostingUrn": "urn:li:x:42", "primaryDescription": {"text": "Co"},
                "footerItems": [{"type": "LISTED_DATE", "timeAt": 86400000}]}
        row = linkedin.parse_jobs({"elements": [{"jobCardUnion": {"jobPostingCard": card}}, {}]}, 5)[0]
        self.assertEqual((row["id"], row["listed"]), ("42", "1970-01-02"))
        self.assertEqual(self.code(linkedin.check_landing, "/checkpoint/challenge"), "BLOCKED")
        self.assertEqual(self.code(linkedin.check_landing, "/authwall"), "NEED_LOGIN")
        linkedin.check_landing("/jobs/")


class Commands(Private):
    def main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            status = cli.main(list(argv))
        return status, json.loads(out.getvalue())

    def test_an_agent_cannot_do_setup_or_login(self):
        with mock.patch("sys.stdin", io.StringIO("ACCEPT\n")):
            for argv in (["setup"], ["skill"], ["login", "x"], ["login", "bilibili"], ["import-session", "x"]):
                status, out = self.main(*argv)
                self.assertEqual((status, out["error"]["code"]), (1, "NEED_SETUP"))

    def test_bad_input_and_no_details_of_an_internal_error(self):
        self.assertEqual(self.main("x", "search", "a", "--limit", "99")[1]["error"]["code"], "BAD_INPUT")
        with mock.patch.object(cli, "_read", side_effect=ValueError("SECRET")):
            out = self.main("x", "search", "a")[1]
        self.assertNotIn("SECRET", json.dumps(out))

    def test_a_block_starts_a_cooldown(self):
        with mock.patch.object(cli, "_browser", side_effect=ReachError("BLOCKED", "b")):
            self.assertEqual(self.main("reddit", "search", "a")[1]["error"]["code"], "BLOCKED")
            self.assertEqual(self.main("reddit", "search", "a")[1]["error"]["code"], "RATE_LIMITED")
            self.assertEqual(self.main("reddit", "search", "a", "--bypass", "x")[1]["error"]["code"], "BAD_INPUT")
            with mock.patch.object(store, "MIN_INTERVAL", 0):
                self.assertEqual(self.main("reddit", "search", "a", "--bypass", "1m")[1]["error"]["code"], "BLOCKED")
        self.assertGreater(store.load("rate-reddit")["cooldown_until"], time.time() + 3000)


if __name__ == "__main__":
    unittest.main()
