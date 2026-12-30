"""The public web fallback of the replica method. Off by default.

It sends the search text to Exa (mcp.exa.ai), or the post link to Jina (r.jina.ai). It never sends
a session. As in Agent-Reach, it runs only when the site tool failed for a technical reason.
"""

import json
import re
import urllib.error
import urllib.request

from .errors import NOT_FOUND, SITE_CHANGED, ReachError
from .sites import linkedin, reddit

SCOPES = {"reddit": ("reddit.com/r/",), "x": ("x.com/", "twitter.com/"), "linkedin": ("linkedin.com/jobs/view/",)}
#: Actions that have a public route in Agent-Reach.
ACTIONS = {("reddit", "search"), ("reddit", "read"), ("x", "search"), ("linkedin", "jobs"), ("linkedin", "read")}
_HEADER = re.compile(r"^(Title|URL|Published|Author):\s*(.*)$")
_WALL = re.compile(r"log\s*in|sign\s*in|join\b|just a moment|prove your humanity|access denied|security verification", re.I)


def _request(url: str, data: bytes | None = None, headers: dict | None = None) -> str:
    request = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read(5_000_000).decode("utf-8", "replace")
    except (OSError, urllib.error.HTTPError) as exc:
        raise ReachError(SITE_CHANGED, f"The public web service failed ({type(exc).__name__})") from None


def _item(title=None, url=None, author=None, published=None, text=None) -> dict:
    return {"title": title or None, "url": url or None, "author": author or None, "published_at": published or None,
            "text": text or None, "raw": {"access": "public", "completeness_verified": False}}


def parse_exa(text: str) -> list:
    items = []
    for block in re.split(r"\n(?=Title: )", "\n" + text.strip()):
        fields, body = {}, []
        for line in block.strip().splitlines():
            match = _HEADER.match(line) if not body else None
            if match:
                fields[match[1]] = None if match[2].strip() == "N/A" else match[2].strip()
            elif line.strip() not in ("Highlights:", "Text:"):
                body.append(line)
        if fields.get("URL"):
            items.append(_item(fields.get("Title"), fields["URL"], fields.get("Author"), fields.get("Published"),
                               "\n".join(body).strip()))
    return items


def _in_scope(site: str, url: str) -> bool:
    match = re.match(r"https://(?:[a-z-]+\.)?((?:reddit|x|twitter|linkedin)\.com/.*)", url)
    return bool(match) and match[1].startswith(SCOPES[site])


def search(site: str, query: str, limit: int, location: str | None = None) -> list:
    scope = " OR ".join("site:" + s for s in SCOPES[site])
    words = f"({query} {location or ''}".rstrip() + f") ({scope})"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "web_search_exa", "arguments": {
        "query": words, "objective": words, "numResults": limit}}}
    raw = _request("https://mcp.exa.ai/mcp", json.dumps(body).encode(), {
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    lines = [line[5:] for line in raw.splitlines() if line.startswith("data:")] or [raw]
    try:
        content = json.loads(lines[-1])["result"]["content"]
    except (ValueError, KeyError, TypeError):
        raise ReachError(SITE_CHANGED, "The public search gave an unknown reply") from None
    found = parse_exa("\n".join(c.get("text", "") for c in content))
    return [item for item in found if _in_scope(site, item["url"])][:limit]


def read(site: str, target: str) -> list:
    if site == "reddit":
        url = f"https://www.reddit.com/comments/{reddit.post_id(target)}/"
    else:
        url = f"https://www.linkedin.com/jobs/view/{linkedin.job_id(target)}/"
    body = _request("https://r.jina.ai/" + url, headers={"Accept": "text/plain"})
    head, _, text = body.partition("Markdown Content:")
    if re.search(r"returned error (?:404|410)\b", head):
        raise ReachError(NOT_FOUND, "The public page does not exist")
    title = re.search(r"^Title:\s*(.*)$", head, re.M)
    title = title[1].strip() if title else ""
    if len(text.strip()) < 80 or _WALL.match(title) or "blocked by network security" in text[:500].lower():
        return []
    return [_item(title, url, text=text.strip())]


def attempt(site: str, action: str, target: str, limit: int = 5, location: str | None = None) -> list:
    """Rows, or an empty list when there is no usable public result."""
    if (site, action) not in ACTIONS:
        return []
    return read(site, target) if action == "read" else search(site, target, limit, location)
