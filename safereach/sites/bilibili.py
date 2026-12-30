"""Bilibili: search, one video, the hot list, and subtitles. Uses the data addresses of the Bilibili page."""

import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from ..errors import BAD_INPUT, BLOCKED, NEED_LOGIN, NOT_FOUND, RATE_LIMITED, SITE_CHANGED, ReachError
from . import dig, json_reply

HOME = "/"
API = "https://api.bilibili.com"
_ID = r"BV[0-9A-Za-z]{10}"


class _Stop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _long_link(path: str) -> str:
    """The address behind a b23.tv short link. The redirect is read, not followed."""
    try:
        urllib.request.build_opener(_Stop).open(
            urllib.request.Request("https://b23.tv" + path, method="HEAD", headers={"User-Agent": "Mozilla/5.0"}),
            timeout=15).close()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.headers.get("Location") or ""
    except OSError:
        pass
    return ""


def video_id(target: str) -> str:
    target = target.strip()
    if re.fullmatch(_ID, target):
        return target
    for _ in range(2):
        parts = urlsplit(target)
        host = (parts.hostname or "").lower()
        match = re.match(rf"/video/({_ID})(?:/|$)", parts.path)
        if parts.scheme == "https" and host in ("bilibili.com", "www.bilibili.com", "m.bilibili.com") and match:
            return match[1]
        if parts.scheme != "https" or host != "b23.tv" or not re.fullmatch(r"/[0-9A-Za-z]{1,20}", parts.path):
            break
        if re.fullmatch("/" + _ID, parts.path):
            return parts.path[1:]
        target = _long_link(parts.path)
    raise ReachError(BAD_INPUT, "Give a Bilibili video link or a BV id")


def _data(browser, path: str, **query):
    reply = browser.fetch("GET", f"{API}{path}?{urlencode(query)}")
    if reply["status"] == 412:
        raise ReachError(BLOCKED, "Bilibili: the security control refused the request")
    data = json_reply(reply, "Bilibili")
    code = dig(data, "code")
    if code == 0:
        return data.get("data") or {}
    kind = {-404: NOT_FOUND, 62002: NOT_FOUND, 62004: NOT_FOUND, -400: BAD_INPUT, -101: NEED_LOGIN, -412: BLOCKED,
            -352: BLOCKED, -799: RATE_LIMITED, -509: RATE_LIMITED}.get(code, SITE_CHANGED)
    raise ReachError(kind, f"Bilibili replied with code {code}")


def _time(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if isinstance(value, (int, float)) and value else None


def _video(row: dict) -> dict:
    stat = row.get("stat") or {}
    return {
        "id": row.get("bvid"),
        "title": row.get("title"),
        "author": (row.get("owner") or {}).get("name"),
        "created_at": _time(row.get("pubdate")),
        "seconds": row.get("duration"),
        "views": stat.get("view"),
        "likes": stat.get("like"),
        "comment_count": stat.get("reply"),
        "url": f"https://www.bilibili.com/video/{row.get('bvid')}",
        "description": row.get("desc"),
    }


def parse_search(data: dict, limit: int) -> list:
    rows = data.get("result") or []
    if not isinstance(rows, list):
        raise ReachError(SITE_CHANGED, "Bilibili: the list has an unknown format")
    return [{
        "id": row.get("bvid"),
        "title": re.sub(r"</?em[^>]*>", "", row.get("title") or ""),  # the site marks the search words
        "author": row.get("author"),
        "created_at": _time(row.get("pubdate")),
        "length": row.get("duration"),
        "views": row.get("play"),
        "likes": row.get("like"),
        "url": f"https://www.bilibili.com/video/{row.get('bvid')}",
        "description": row.get("description"),
    } for row in rows if row.get("bvid")][:limit]


def search(browser, query: str, limit: int) -> list:
    return parse_search(_data(browser, "/x/web-interface/search/type", search_type="video", keyword=query, page=1), limit)


def read(browser, target: str) -> list:
    return [_video(_data(browser, "/x/web-interface/view", bvid=video_id(target)))]


def hot(browser, target: str, limit: int) -> list:
    return [_video(row) for row in _data(browser, "/x/web-interface/popular", ps=limit, pn=1).get("list") or []][:limit]


def subtitle(browser, target: str) -> list:
    """Subtitle text of the first part. Bilibili shows most subtitles only to a user who is logged in."""
    video = _data(browser, "/x/web-interface/view", bvid=video_id(target))
    info = _data(browser, "/x/player/v2", bvid=video["bvid"], cid=video.get("cid"))
    tracks = [t for t in dig(info, "subtitle", "subtitles") or [] if t.get("subtitle_url")]
    if not tracks:
        if info.get("need_login_subtitle") or not info.get("login_mid"):
            raise ReachError(NEED_LOGIN, "Bilibili shows subtitles only after a login. "
                                         "The user must run: safereach login bilibili")
        raise ReachError(NOT_FOUND, "This video has no subtitles")
    link = tracks[0]["subtitle_url"]
    body = json_reply(browser.fetch("GET", "https:" + link if link.startswith("//") else link), "Bilibili subtitles")
    lines = dig(body, "body")
    if not isinstance(lines, list):
        raise ReachError(SITE_CHANGED, "Bilibili: the subtitles have an unknown format")
    return [{**_video(video), "language": tracks[0].get("lan"), "text": "\n".join(str(n.get("content", "")) for n in lines)}]
