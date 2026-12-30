"""The `replica` method: our own copy of the way Agent-Reach gets data.

    this file -> OpenCLI command -> OpenCLI daemon (127.0.0.1:19825) -> OpenCLI extension -> browser -> site

It uses the same OpenCLI version, commands and result format as Agent-Reach 1.6.3
(https://github.com/Panniantong/Agent-Reach, MIT). No Agent-Reach code is installed. See NOTICE.
SECURITY.md lists the differences.
"""

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import programs, store
from .errors import (BAD_INPUT, BLOCKED, BUSY, NEED_LOGIN, NEED_SETUP, NOT_FOUND, RATE_LIMITED, SITE_CHANGED, TIMEOUT,
                     ReachError)
from .sites import bilibili, linkedin, reddit, x

FILES = Path(__file__).resolve().parents[1] / "replica"
EXTENSION = FILES / "extension"
PORT = 19825  # fixed in the OpenCLI extension
MIN_NODE = (20, 18, 1)
COMMAND_TIMEOUT = 120

#: The only OpenCLI commands that this tool runs. OpenCLI also has write commands; they are not here.
COMMANDS = {
    ("reddit", "search"): ("reddit", "search"),
    ("reddit", "read"): ("reddit", "read"),
    ("reddit", "subreddit"): ("reddit", "subreddit"),
    ("x", "search"): ("twitter", "search"),
    ("x", "profile"): ("twitter", "profile"),
    ("x", "posts"): ("twitter", "tweets"),
    ("x", "thread"): ("twitter", "thread"),
    ("linkedin", "jobs"): ("linkedin", "search"),
    ("linkedin", "read"): ("linkedin", "job-detail"),
    ("bilibili", "search"): ("bilibili", "search"),
    ("bilibili", "read"): ("bilibili", "video"),
    ("bilibili", "hot"): ("bilibili", "hot"),
    ("bilibili", "subtitle"): ("bilibili", "subtitle"),
}


# ── install ──


def _folder() -> Path:
    return store.root() / "replica"


def _package() -> Path:
    return _folder() / "node_modules" / "@jackwener" / "opencli"


def _node() -> str:
    node = programs.find("node")
    text = ""
    if node:
        text = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout
    version = tuple(int(n) for n in re.findall(r"\d+", text)[:3])
    if version < MIN_NODE:
        raise ReachError(NEED_SETUP, "The replica method needs Node.js 20.18.1 or newer. Windows: "
                                     "winget install OpenJS.NodeJS.LTS, then open a new terminal")
    return node


def installed() -> bool:
    try:
        saved = (_folder() / "package-lock.json").read_bytes()
    except OSError:
        return False
    return (_package() / "dist/src/main.js").is_file() and saved == (FILES / "package-lock.json").read_bytes()


def install(progress=lambda message: None) -> None:
    """Install OpenCLI with the versions and SHA-512 hashes in package-lock.json. No install script runs."""
    if installed():
        return
    _node()
    npm = programs.find("npm")
    if not npm:
        raise ReachError(NEED_SETUP, "npm is not installed. Install Node.js again")
    progress("Installation of OpenCLI 2.0.3 (18 packages, fixed hashes)")
    folder = _folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(FILES / "package.json", folder / "package.json")
    lock = folder / "package-lock.json"
    shutil.copyfile(FILES / "package-lock.json", lock)
    done = subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=folder, timeout=600,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        lock.unlink()
        last = (done.stderr.strip().splitlines() or ["no message"])[-1]
        raise ReachError(NEED_SETUP, f"npm could not install OpenCLI: {last[:200]}")


# ── OpenCLI ──


def _environment(profile: str = "") -> dict:
    """OpenCLI gets a private home folder, so it does not load plugins from ~/.opencli."""
    home = str(_folder() / "home")
    os.makedirs(home, mode=0o700, exist_ok=True)
    return {**store.environment(), "HOME": home, "USERPROFILE": home, "OPENCLI_PROFILE": profile, "OPENCLI_WINDOW": "background",
            "CI": "1"}  # CI stops the OpenCLI update check


def _status() -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}/status", headers={"X-OpenCLI": "1"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=2) as response:
            value = json.loads(response.read(1 << 17))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@contextlib.contextmanager
def _daemon(node: str):
    """Run our own OpenCLI daemon for one command. Never use a daemon that a different program started."""
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise ReachError(BUSY, f"A different program uses port {PORT}, possibly your own OpenCLI. Close it")
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    process = subprocess.Popen([node, str(_package() / "dist/src/daemon.js")], env=_environment(), cwd=_folder(), **quiet,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 15
        while _status().get("pid") != process.pid:
            if process.poll() is not None or time.monotonic() > deadline:
                raise ReachError(NEED_SETUP, "The OpenCLI daemon did not start")
            time.sleep(0.1)
        yield
    finally:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)


def _connected(browser) -> str:
    """Wait until the extension of our browser is connected to our daemon. Returns its OpenCLI profile id."""
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        profile = browser.extension_value("opencli_context_id_v1")
        if profile and profile in json.dumps(_status()):
            return profile
        time.sleep(0.3)
    raise ReachError(TIMEOUT, "The OpenCLI extension did not connect")


def _error(output: str) -> ReachError:
    """Change the OpenCLI error text to one of our codes. The rules are the same as in Agent-Reach."""
    def field(name):
        match = re.search(rf"^\s+{name}:\s*(.+)$", output, re.M)
        return match[1].strip().strip("'\"") if match else ""
    code, message = field("code").upper(), (field("message") or "OpenCLI failed")[:300]
    low = message.lower()
    if code in ("ACCOUNT_RISK", "CAPTCHA_REQUIRED") or any(
            w in low for w in ("captcha", "account_risk", "network security", "challenge", "http 412", "(-412)", "(-352)")):
        kind = BLOCKED
    elif code in ("RATE_LIMITED", "RATE_LIMIT") or "http 429" in low or "too many requests" in low or "(-799)" in low:
        kind = RATE_LIMITED
    elif "http 404" in low or "(-404)" in low or "(62002)" in low or code == "NOT_FOUND":
        kind = NOT_FOUND
    elif "AUTH" in code or "LOGIN" in code or any(
            w in low for w in ("login", "log in", "logged in", "sign in", "http 401")):
        kind = NEED_LOGIN
        message += ". The user must run: safereach login SITE"
    elif "TIMEOUT" in code or "timed out" in low:
        kind = TIMEOUT
    else:
        kind = SITE_CHANGED
    return ReachError(kind, f"OpenCLI: {message}")


def opencli(node: str, profile: str, arguments: list[str], target: str | None) -> list[dict]:
    """Run one read command. `--` stops OpenCLI from reading the user's text as an option."""
    try:
        done = subprocess.run([node, str(_package() / "dist/src/main.js"), *arguments, "-f", "json",
                               *(["--", target] if target else [])],
                              env=_environment(profile), cwd=_folder(), timeout=COMMAND_TIMEOUT, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise ReachError(TIMEOUT, "OpenCLI did not finish") from None
    try:
        data = json.loads(done.stdout)
    except ValueError:
        raise _error(done.stdout + "\n" + done.stderr) from None
    if isinstance(data, dict) and data.get("ok") is False:
        error = data.get("error") if isinstance(data.get("error"), dict) else {}
        raise _error("\n".join(f"  {k}: {v}" for k, v in error.items()))
    if isinstance(data, dict):
        data = data.get("items") or data.get("data") or [data]
    rows = [_item(row) for row in data if isinstance(row, dict)]
    if not rows:
        raise ReachError(SITE_CHANGED, "OpenCLI finished but returned no items")
    return rows


def _item(row: dict) -> dict:
    """The Agent-Reach result format."""
    def pick(*keys):
        for key in keys:
            value = row.get(key)
            if isinstance(value, dict):
                value = value.get("nickname") or value.get("name") or value.get("username")
            if value not in (None, ""):
                return str(value)
        return None
    created = row.get("created_utc") or row.get("pubdate_ts")
    return {
        "title": pick("title", "name"),
        "url": pick("url", "link"),
        "author": pick("author", "user", "nickname", "username"),
        "published_at": datetime.fromtimestamp(created, timezone.utc).isoformat() if isinstance(created, (int, float))
        else pick("published_at", "created_at", "time", "date"),
        "text": pick("content", "text", "desc", "description", "body"),
        "raw": row,
    }


# ── the read actions ──


def plan(site: str, action: str, target: str, limit: int = 10, location: str | None = None) -> tuple[list, str | None]:
    """(OpenCLI arguments, target). The target goes through the same checks as in the direct method."""
    if (site, action) not in COMMANDS:
        raise ReachError(BAD_INPUT, "This action is not on the read-only list")
    arguments = list(COMMANDS[site, action])
    if site == "bilibili" and action in ("read", "subtitle"):
        return arguments, bilibili.video_id(target)
    if action == "read":
        if site == "reddit":
            return [*arguments, "--limit", "20"], reddit.post_id(target)
        return arguments, f"https://www.linkedin.com/jobs/view/{linkedin.job_id(target)}"
    if action == "profile":
        return arguments, x.handle(target)
    if action == "thread":
        return arguments, x.post_id(target)
    arguments += ["--limit", str(limit)]
    if action == "posts":
        target = x.handle(target)
    elif action == "subreddit":
        target = reddit.subreddit_name(target)
    elif action == "hot":
        target = None
    if location:
        arguments.append(f"--location={location}")
    return arguments, target


def run(open_browser, site: str, action: str, target: str, limit: int = 10, location: str | None = None) -> list:
    arguments, target = plan(site, action, target, limit, location)
    if not installed():
        raise ReachError(NEED_SETUP, "The replica method is not installed. The user must run: safereach setup --replica")
    node = _node()
    with _daemon(node), open_browser(extension=EXTENSION) as browser:
        try:
            rows = opencli(node, _connected(browser), arguments, target)
        except ReachError as exc:
            if action == "subtitle" and "returned no data" in exc.message:
                raise ReachError(NOT_FOUND, "No subtitles for this browser session. Most subtitles need a login. "
                                            "The user can run: safereach login bilibili") from None
            raise
    if site == "bilibili" and action == "read":  # OpenCLI gives one row for each field
        video = {row["raw"].get("field"): row["raw"].get("value") for row in rows}
        video.update(author=re.sub(r" \(mid: \d+\)$", "", video.get("author") or ""),
                     pubdate_ts=int(video.get("pubdate_ts") or 0), url=f"https://www.bilibili.com/video/{target}")
        return [_item(video)]
    if site == "bilibili" and action == "subtitle":  # OpenCLI gives one row for each line
        return [{**_item({"url": f"https://www.bilibili.com/video/{target}"}), "raw": {"lines": len(rows)},
                 "text": "\n".join(row["text"] or "" for row in rows)}]
    if (site, action) == ("reddit", "read"):  # one item: the post, then its comments
        post, comments = rows[0], rows[1:]
        post["text"] = "\n".join([post["text"] or "", *(f"\n@{c['author'] or ''}: {c['text'] or ''}" for c in comments)])
        post["raw"] = {"post": post["raw"], "comments": [c["raw"] for c in comments]}
        return [post]
    return rows if action == "thread" else rows[:limit]
