"""Reddit: search, one post with comments, and a subreddit list. Uses the site's .json pages."""

import re
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from ..errors import BAD_INPUT, SITE_CHANGED, ReachError
from . import dig, json_reply

HOME = "/"
SORTS = ("hot", "new", "top", "rising")


def _post(data: dict) -> dict:
    created = data.get("created_utc")
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "subreddit": data.get("subreddit"),
        "author": data.get("author"),
        "score": data.get("score"),
        "comment_count": data.get("num_comments"),
        "created_at": datetime.fromtimestamp(created, timezone.utc).isoformat() if isinstance(created, (int, float)) else None,
        "url": f"https://www.reddit.com/comments/{data.get('id')}/",
        "text": data.get("selftext") or "",
        "link": data.get("url_overridden_by_dest"),
    }


def _posts(payload, limit: int) -> list:
    children = dig(payload, "data", "children")
    if not isinstance(children, list):
        raise ReachError(SITE_CHANGED, "Reddit: the list has an unknown format")
    return [_post(c["data"]) for c in children if c.get("kind") == "t3"][:limit]


def post_id(target: str) -> str:
    target = target.strip()
    if "/" in target:
        parts = urlsplit(target)
        host = (parts.hostname or "").lower()
        match = re.match(r"(?:/r/[^/]+)?/comments/([a-z0-9]{1,12})(?:/|$)", parts.path)
        if parts.scheme == "https" and (host == "reddit.com" or host.endswith(".reddit.com")) and match:
            return match[1]
        if parts.scheme == "https" and host == "redd.it" and re.fullmatch(r"/[a-z0-9]{1,12}/?", parts.path):
            return parts.path.strip("/")
    elif re.fullmatch(r"(?:t3_)?[a-z0-9]{1,12}", target):
        return target.removeprefix("t3_")
    raise ReachError(BAD_INPUT, "Give a Reddit post link or a post id")


def search(browser, query: str, limit: int) -> list:
    query = urlencode({"q": query, "sort": "relevance", "t": "all", "type": "link", "limit": limit, "raw_json": 1})
    return _posts(json_reply(browser.fetch("GET", f"/search.json?{query}"), "Reddit search"), limit)


def subreddit_name(name: str) -> str:
    name = name.strip().removeprefix("r/")
    if not re.fullmatch(r"[A-Za-z0-9_]{2,21}", name):
        raise ReachError(BAD_INPUT, "Give a subreddit name, for example python")
    return name


def subreddit(browser, name: str, limit: int, sort: str = "new") -> list:
    if sort not in SORTS:
        raise ReachError(BAD_INPUT, "The sort order is not correct")
    path = f"/r/{subreddit_name(name)}/{sort}.json?" + urlencode({"limit": limit, "raw_json": 1})
    return _posts(json_reply(browser.fetch("GET", path), "Reddit subreddit"), limit)


def parse_read(payload, limit: int) -> list:
    post = dig(payload, 0, "data", "children", 0, "data")
    roots = dig(payload, 1, "data", "children")
    if not isinstance(post, dict) or not isinstance(roots, list):
        raise ReachError(SITE_CHANGED, "Reddit: the post has an unknown format")
    comments, hidden = [], 0

    def walk(nodes, depth):
        nonlocal hidden
        for node in nodes:
            data = node.get("data") or {}
            if node.get("kind") == "more":
                hidden += data.get("count") or 0
            elif node.get("kind") == "t1":
                if len(comments) < limit:
                    comments.append({"id": data.get("id"), "depth": depth, "author": data.get("author"),
                                     "score": data.get("score"), "text": data.get("body") or ""})
                else:
                    hidden += 1
                walk(dig(data, "replies", "data", "children") or [], depth + 1)

    walk(roots, 0)
    return [{**_post(post), "comments": comments, "comments_not_shown": hidden}]


def read(browser, target: str, limit: int) -> list:
    query = urlencode({"sort": "top", "limit": limit, "depth": 4, "raw_json": 1})
    path = f"/comments/{post_id(target)}.json?{query}"
    return parse_read(json_reply(browser.fetch("GET", path), "Reddit post"), limit)
