"""GitHub: search repositories, and read one repository, issue or pull request. No browser.

direct:  the public GitHub API, without an account. It can see public data only.
replica: the `gh` program with the user's GitHub login, then the public API. This is the way of Agent-Reach.
"""

import json
import re
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

from .. import programs, store
from ..errors import BAD_INPUT, BLOCKED, NEED_LOGIN, NOT_FOUND, RATE_LIMITED, SITE_CHANGED, TIMEOUT, ReachError

API = "https://api.github.com"
JSON, RAW = "application/vnd.github+json", "application/vnd.github.raw"
#: The only addresses that this module reads.
PATHS = re.compile(r"/search/repositories|/repos/[\w.-]+/[\w.-]+(?:/readme|/issues/\d+(?:/comments)?)?")
_TARGET = re.compile(r"(?:https://(?:www\.)?github\.com/)?([\w.-]+)/([\w.-]+?)(?:\.git)?"
                     r"(?:/(?:issues|pull)/(\d{1,10}))?/?(?:[?#].*)?", re.A)


def target_parts(target: str) -> tuple[str, str, str | None]:
    match = _TARGET.fullmatch(target.strip())
    if not match or not match[1].strip(".") or not match[2].strip("."):
        raise ReachError(BAD_INPUT, "Give owner/repo, or a link to a GitHub repository, issue or pull request")
    return match.groups()


def _check(path: str) -> None:
    if not PATHS.fullmatch(path.split("?")[0]):
        raise ReachError(BAD_INPUT, "Request refused: it is not on the read-only list")


def _api(path: str, accept: str = JSON) -> str:
    _check(path)
    request = urllib.request.Request(API + path, headers={
        "Accept": accept, "User-Agent": "safereach", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if urlsplit(response.url).hostname != "api.github.com":
                raise ReachError(SITE_CHANGED, "GitHub sent the request to a different host")
            return response.read(8_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        with exc:
            status, headers = exc.code, exc.headers
        if status in (404, 410):
            raise ReachError(NOT_FOUND, "GitHub: not found, or it is private") from None
        if status == 429 or status == 403 and (headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After")):
            raise ReachError(RATE_LIMITED, "GitHub: the limit without a login is 60 requests in one hour") from None
        if status == 422:
            raise ReachError(BAD_INPUT, "GitHub did not accept the search text") from None
        raise ReachError(SITE_CHANGED, f"GitHub replied with HTTP {status}") from None
    except TimeoutError:
        raise ReachError(TIMEOUT, "GitHub did not answer") from None
    except OSError as exc:
        raise ReachError(TIMEOUT, f"GitHub: no connection ({type(exc).__name__})") from None


def _gh(path: str, accept: str = JSON) -> str:
    """One GET request with the GitHub program. Any problem with the program itself gives NEED_LOGIN."""
    _check(path)
    program = programs.find("gh")
    if not program:
        raise ReachError(NEED_LOGIN, "The gh program is not installed")
    env = {**store.environment(), "GH_TELEMETRY": "false", "DO_NOT_TRACK": "true", "GH_NO_UPDATE_NOTIFIER": "1",
           "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1", "GH_PROMPT_DISABLED": "1"}
    try:
        done = subprocess.run([program, "api", "--hostname", "github.com", "--method", "GET", "-H", f"Accept: {accept}",
                               path.lstrip("/")], env=env, cwd=store.root(), timeout=60, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise ReachError(TIMEOUT, "The gh program did not finish") from None
    if done.returncode == 0:
        return done.stdout
    low = done.stderr.lower()
    if "http 404" in low or "http 410" in low:
        raise ReachError(NOT_FOUND, "GitHub: not found")
    if "rate limit" in low or "http 429" in low:
        raise ReachError(RATE_LIMITED, "GitHub: rate limit")
    if "http 422" in low:
        raise ReachError(BAD_INPUT, "GitHub did not accept the search text")
    if "gh auth login" in low or "authentication" in low or "http 401" in low:
        raise ReachError(NEED_LOGIN, "The gh program has no GitHub login")
    raise ReachError(BLOCKED if "http 451" in low else SITE_CHANGED, "The gh program failed")


def _json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        raise ReachError(SITE_CHANGED, "GitHub: the reply is not JSON") from None


def _repository(row: dict) -> dict:
    return {
        "name": row.get("full_name"),
        "description": row.get("description"),
        "url": row.get("html_url"),
        "owner": (row.get("owner") or {}).get("login"),
        "stars": row.get("stargazers_count"),
        "forks": row.get("forks_count"),
        "open_issues": row.get("open_issues_count"),
        "language": row.get("language"),
        "topics": row.get("topics") or [],
        "license": (row.get("license") or {}).get("spdx_id"),
        "archived": row.get("archived"),
        "created_at": row.get("created_at"),
        "pushed_at": row.get("pushed_at"),
    }


def search(get, query: str, limit: int) -> list:
    data = _json(get("/search/repositories?" + urlencode({"q": query, "per_page": limit})))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ReachError(SITE_CHANGED, "GitHub: the list has an unknown format")
    return [_repository(row) for row in data["items"]][:limit]


def read(get, target: str, limit: int) -> list:
    owner, name, number = target_parts(target)
    base = f"/repos/{owner}/{name}"
    if not number:
        row = _repository(_json(get(base)))
        try:
            row["readme"] = get(base + "/readme", RAW)
        except ReachError as exc:
            if exc.code != NOT_FOUND:
                raise
            row["readme"] = None
        return [row]
    row = _json(get(f"{base}/issues/{number}"))
    comments = _json(get(f"{base}/issues/{number}/comments?per_page={limit}")) if row.get("comments") else []
    return [{
        "title": row.get("title"),
        "kind": "pull request" if "pull_request" in row else "issue",
        "state": row.get("state"),
        "url": row.get("html_url"),
        "author": (row.get("user") or {}).get("login"),
        "created_at": row.get("created_at"),
        "labels": [label.get("name") for label in row.get("labels") or []],
        "comment_count": row.get("comments"),
        "text": row.get("body") or "",
        "comments": [{"author": (c.get("user") or {}).get("login"), "created_at": c.get("created_at"),
                      "text": c.get("body") or ""} for c in comments],
    }]


def _reach_item(row: dict) -> dict:
    """The Agent-Reach result format."""
    text = row.get("readme") or row.get("description") if "name" in row else "\n".join(
        [row["text"], *(f"\n@{c['author'] or ''}: {c['text']}" for c in row["comments"])]).strip()
    raw = {k: v for k, v in row.items() if k not in ("name", "title", "url", "owner", "author", "readme", "text")}
    return {"title": row.get("name") or row.get("title"), "url": row["url"], "author": row.get("owner") or row.get("author"),
            "published_at": row["created_at"], "text": text, "raw": raw}


def run(method: str, action: str, target: str, limit: int) -> list:
    call = {"search": search, "read": read}[action]
    if action == "read":
        target_parts(target)
    if method == "direct":
        return call(_api, target, limit)
    try:
        rows = call(_gh, target, limit)
    except ReachError as exc:
        if exc.code not in (NEED_LOGIN, SITE_CHANGED, TIMEOUT):
            raise
        rows = call(_api, target, limit)  # as in Agent-Reach: the public API is the second way
    return [_reach_item(row) for row in rows]
