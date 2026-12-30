"""X: search, profile, posts of a user, and a thread.

The tool opens the normal X page and reads the data replies that the page gets. It does not
send its own requests, so it needs no operation ids and no web token. X changes those often.
"""

import re
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from ..errors import BAD_INPUT, BLOCKED, NEED_LOGIN, NOT_FOUND, SITE_CHANGED, ReachError
from . import dig, json_reply

HOME = None  # each function opens the page that it needs
WAIT = 30  # seconds for the page to get its data


# The path, and if the page is a Cloudflare bot check. The tool never tries to pass a check.
_WHERE = """() => [location.pathname, document.title === 'Just a moment...' ||
  !!document.querySelector('script[src*="/challenge-platform/"][src*="/orchestrate/"]')]"""


def _data(status: int, text: str):
    data = json_reply({"status": status, "text": text}, "X")
    return data if isinstance(data, dict) else {}


def _found(data: dict) -> dict:
    """X gives an empty `data` when a user or a post does not exist."""
    if data.get("data") == {} and not data.get("errors"):
        raise ReachError(NOT_FOUND, "X: not found")
    user = dig(data, "data", "user_result_by_screen_name", "result") or dig(data, "data", "user", "result")
    if dig(user, "__typename") == "UserUnavailable":
        raise ReachError(NOT_FOUND, "X: the account is not available")
    return data


def _nodes(value):
    """Every dict in a reply. X moves its data between levels, so we do not use fixed paths."""
    if isinstance(value, dict):
        yield value
        value = value.values()
    elif not isinstance(value, list):
        return
    for item in value:
        yield from _nodes(item)


def _capture(browser, path: str, operations: str, use):
    result = browser.capture(path, rf"(?:/i/api)?/graphql/[A-Za-z0-9_-]+/(?:{operations})", use, WAIT)
    if result is not None:
        return result
    landed, bot_check = browser.evaluate(_WHERE)
    if bot_check or landed.startswith("/account/access"):
        raise ReachError(BLOCKED, "X wants a check that a person must do. The user must run: safereach login x")
    if not browser.cookies().get("auth_token") or re.match(r"/(?:i/flow|login)", landed):
        raise ReachError(NEED_LOGIN, "X did not show the data without a login. The user must run: safereach login x")
    raise ReachError(SITE_CHANGED, "X: the page did not receive the expected data")


def _time(milliseconds, text) -> str | None:
    if isinstance(milliseconds, (int, float)):
        return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat()
    try:
        return datetime.strptime(text, "%a %b %d %H:%M:%S %z %Y").isoformat()
    except (TypeError, ValueError):
        return None


def _tweet(result) -> dict | None:
    if isinstance(result, dict) and isinstance(result.get("tweet"), dict):
        result = result["tweet"]
    if not isinstance(result, dict) or not str(result.get("rest_id") or "").isdigit():
        return None
    user = dig(result, "core", "user_results", "result") or {}
    # X has two reply formats: the older one has all in `legacy`, the newer one has `details` and `counts`.
    old = result.get("legacy") or {}
    new, counts = result.get("details") or {}, result.get("counts") or old
    return {
        "id": result["rest_id"],
        "author": dig(user, "core", "screen_name") or dig(user, "legacy", "screen_name"),
        "text": dig(result, "note_tweet", "note_tweet_results", "result", "text")
        or new.get("full_text") or old.get("full_text") or "",
        "created_at": _time(new.get("created_at_ms"), old.get("created_at")),
        "likes": counts.get("favorite_count"),
        "reposts": counts.get("retweet_count"),
        "replies": counts.get("reply_count"),
        "views": dig(result, "views", "count"),
        "reply_to": dig(result, "reply_to_results", "rest_id") or old.get("in_reply_to_status_id_str"),
        "url": f"https://x.com/i/status/{result['rest_id']}",
    }


def parse_timeline(instructions, limit: int) -> list:
    """All posts in site order. Advertisements and pinned posts are not included."""
    if not isinstance(instructions, list):
        raise ReachError(SITE_CHANGED, "X: the timeline has an unknown format")
    rows, seen = [], set()

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if "TimelinePinEntry" in (value.get("type"), value.get("__typename")) or any(
                    k.lower().startswith("promoted") and v is not None for k, v in value.items()):
                return
            if "tweet_results" in value:
                row = _tweet(dig(value, "tweet_results", "result"))
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    rows.append(row)
                return
            for item in value.values():
                visit(item)

    visit(instructions)
    return rows[:limit]


def _handle(name: str) -> str:
    name = name.strip().removeprefix("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", name):
        raise ReachError(BAD_INPUT, "Give an X user name, for example OpenAI")
    return name


def _posts(limit: int):
    """A reply reader: the posts of the first reply that has a timeline."""
    def use(status, text):
        for node in _nodes(_found(_data(status, text))):
            if isinstance(node.get("instructions"), list):
                return parse_timeline(node["instructions"], limit)
        return None
    return use


def search(browser, query: str, limit: int) -> list:
    path = "/search?" + urlencode({"q": query, "src": "typed_query", "f": "top"})
    return _capture(browser, path, r"SearchTimeline|SearchByRawQuery", _posts(limit))


def profile(browser, name: str) -> list:
    handle = _handle(name)

    def use(status, text):
        for user in _nodes(_found(_data(status, text))):
            old, core = user.get("legacy") or {}, user.get("core") or {}
            screen = dig(core, "screen_name") or dig(old, "screen_name")
            followers = dig(user, "relationship_counts", "followers")
            followers = dig(old, "followers_count") if followers is None else followers
            if not screen or screen.lower() != handle.lower() or followers is None:
                continue
            return [{
                "username": screen,
                "name": core.get("name") or old.get("name"),
                "bio": dig(user, "profile_bio", "description") or old.get("description"),
                "location": dig(user, "location", "location") or old.get("location"),
                "followers": followers,
                "following": dig(user, "relationship_counts", "following") or old.get("friends_count"),
                "posts": dig(user, "tweet_counts", "tweets") or old.get("statuses_count"),
                "created_at": _time(core.get("created_at_ms"), core.get("created_at") or old.get("created_at")),
                "url": f"https://x.com/{screen}",
            }]
        return None

    return _capture(browser, f"/{handle}", "UserByScreenName", use)


def posts(browser, name: str, limit: int) -> list:
    return _capture(browser, f"/{_handle(name)}", r"UserByScreenName|UserOriginalsTimeline|UserTweets", _posts(limit))


def post_id(target: str) -> str:
    target = target.strip()
    if re.fullmatch(r"[0-9]{1,20}", target):
        return target
    parts = urlsplit(target)
    match = re.match(r"/[^/]+/status/([0-9]{1,20})(?:/|$)", parts.path)
    if parts.scheme == "https" and parts.hostname in ("x.com", "www.x.com", "twitter.com", "www.twitter.com") and match:
        return match[1]
    raise ReachError(BAD_INPUT, "Give an X post link or a post id")


def thread(browser, target: str, limit: int) -> list:
    return _capture(browser, f"/i/status/{post_id(target)}", "TweetDetail", _posts(limit))
