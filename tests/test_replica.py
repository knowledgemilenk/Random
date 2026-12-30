"""The full replica chain: real OpenCLI, daemon, extension and browser, against the local fake site."""

import shutil
import unittest
from pathlib import Path
from unittest import mock

from safereach import replica
from tests import test_browser


def _tweet(number, text):
    user = {"rest_id": "9", "core": {"screen_name": "u", "name": "U"}, "legacy": {"screen_name": "u", "name": "U"}}
    return {"__typename": "Tweet", "rest_id": number, "core": {"user_results": {"result": user}}, "views": {"count": "1"},
            "legacy": {"full_text": text, "favorite_count": 4, "created_at": "Tue Mar 21 20:50:14 +0000 2006",
                       "user_id_str": "9", "conversation_id_str": "20", "id_str": number}}


def _timeline(*tweets):
    return [{"type": "TimelineAddEntries", "entries": [
        {"entryId": f"tweet-{t['rest_id']}", "content": {"entryType": "TimelineTimelineItem", "itemContent": {
            "itemType": "TimelineTweet", "tweet_results": {"result": t}}}} for t in tweets]}]


USER = {"__typename": "User", "rest_id": "7", "core": {"screen_name": "OpenAI", "name": "OpenAI"},
        "legacy": {"screen_name": "OpenAI", "name": "OpenAI", "followers_count": 7, "description": "bio"}}
REPLIES = {
    "SearchTimeline": {"data": {"search_by_raw_query": {"search_timeline": {"timeline": {
        "instructions": _timeline(_tweet("5", "hi"))}}}}},
    "UserByScreenName": {"data": {"user": {"result": USER}}},
    "UserTweets": {"data": {"user": {"result": {"timeline_v2": {"timeline": {
        "instructions": _timeline(_tweet("6", "mine"))}}}}}},
    "TweetDetail": {"data": {"threaded_conversation_with_injections_v2": {
        "instructions": _timeline(_tweet("20", "first"), _tweet("21", "second"))}}},
}
JOB = "<h1>Dev</h1><section><h2>About the job</h2><p>Write code.</p></section>"


class Handler(test_browser.Handler):
    def _answer(self):
        host, path = self.headers["Host"].split(":")[0], self.path.split("?")[0]
        name = path.rsplit("/", 1)[-1]
        if host == "x.com" and "/graphql/" in path:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.seen.append((host, self.command, self.path, dict(self.headers), ""))
            return self._send(REPLIES.get(name, {}))
        if host == "api.bilibili.com":
            path = path.replace("/wbi/", "/")
            data = test_browser.BILIBILI.get(path, {"wbi_img": {n: "https://i0.hdslb.com/bfs/wbi/" + 32 * "a" + ".png"
                                                                for n in ("img_url", "sub_url")}})
            return self._send({"code": 0, "message": "0", "data": data})
        if "currentJobId=42" in self.path:
            return self._send(JOB, "text/html")
        if name in ("", "home", "search") or path.startswith("/jobs/"):
            # OpenCLI runs inside the page, so a hostile page can disturb it. This page is a normal one.
            return self._send("<title>Fake</title><p>Welcome</p>", "text/html")
        return super()._answer()

    do_GET = do_POST = _answer


@unittest.skipUnless(shutil.which("node") and shutil.which("npm"), "needs Node.js")
class Replica(test_browser.RealBrowser):
    handler = Handler

    def setUp(self):
        super().setUp()
        folder = mock.patch.object(replica, "_folder", lambda: Path(self.certs.name) / "replica")
        folder.start()
        self.addCleanup(folder.stop)
        replica.install()

    def check(self, site, keys, *cases):
        self.assertEqual(self.main("method", "replica")["method"], "replica")
        if keys:
            with mock.patch("getpass.getpass", side_effect=keys):
                self.assertTrue(self.main("import-session", site)["ok"])
        for argv, key, value in cases:
            with self.subTest(argv):
                out = self.main(site, *argv)
                self.assertTrue(out["ok"], out)
                self.assertEqual(out["method"], "replica")
                self.assertIn(value, out["items"][0][key])

    def test_x(self):
        self.main("method", "replica")
        self.assertEqual(self.main("x", "search", "a")["error"]["code"], "NEED_LOGIN")
        self.check("x", ["TOKEN-VALUE-123", "csrf1"], (("search", "a & --b"), "text", "hi"),
                   (("profile", "OpenAI"), "title", "OpenAI"), (("posts", "OpenAI"), "text", "mine"),
                   (("thread", "20"), "text", "first"))
        self.assertEqual(self.main("x", "thread", "20", "--method", "direct")["method"], "direct")

    def test_reddit(self):
        self.check("reddit", None, (("search", "a"), "title", "Hello"), (("subreddit", "python"), "title", "Sub"),
                   (("read", "1abc"), "text", "note"))

    def test_linkedin(self):
        self.check("linkedin", ["a", '"ajax:1"'], (("jobs", "dev", "--location", "London"), "title", "Dev"),
                   (("read", "42"), "text", "Write code."))

    def test_bilibili(self):
        self.check("bilibili", None, (("search", "a"), "title", "A word"), (("hot",), "title", "Video"),
                   (("read", "BV1xx411c7mD"), "author", "up"), (("subtitle", "BV1xx411c7mD"), "text", "line 2"))


for _name in dir(test_browser.RealBrowser):
    if _name.startswith("test_") and _name not in vars(Replica):
        setattr(Replica, _name, None)  # these run in test_browser

if __name__ == "__main__":
    unittest.main()
