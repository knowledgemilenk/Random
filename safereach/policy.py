"""The security rules: which hosts the browser can reach, and which requests we can send.

Every site request goes through `check`. There is no rule for a write operation.
"""

import re
from urllib.parse import urlsplit

from .errors import BAD_INPUT, ReachError

ORIGINS = {
    "reddit": "https://www.reddit.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "bilibili": "https://www.bilibili.com",
}

#: Hosts the browser can resolve while it reads one site. All other hosts fail.
HOSTS = {
    "reddit": ("reddit.com", "*.reddit.com", "*.redditstatic.com", "*.redditmedia.com", "*.redd.it"),
    "x": ("x.com", "*.x.com", "twitter.com", "*.twitter.com", "*.twimg.com"),
    "linkedin": ("linkedin.com", "*.linkedin.com", "*.licdn.com"),
    "bilibili": ("bilibili.com", "*.bilibili.com", "*.hdslb.com"),
}

#: Extra hosts for the manual login window only (CAPTCHA and "sign in with" providers).
LOGIN_HOSTS = (
    "*.google.com", "*.gstatic.com", "*.googleapis.com", "*.recaptcha.net", "*.hcaptcha.com",
    "*.arkoselabs.com", "*.funcaptcha.com", "challenges.cloudflare.com", "appleid.apple.com", "*.cdn-apple.com",
    "*.geetest.com", "*.geevisit.com",
)

#: Hosts that send the data of the page. Browser.capture() reads replies only from these.
DATA_HOSTS = {"reddit": (), "x": ("x.com", "api.x.com"), "linkedin": (), "bilibili": ()}

#: (method, pattern). The pattern is a path on the site itself, or a host and a path.
RULES = {
    "reddit": (
        ("GET", r"/search\.json"),
        ("GET", r"/r/[A-Za-z0-9_]{2,21}/(?:hot|new|top|rising)\.json"),
        ("GET", r"/comments/[a-z0-9]{1,12}\.json"),
    ),
    "x": (),  # the tool sends no request to X: it reads the replies that the X page gets
    "linkedin": (
        ("GET", r"/voyager/api/voyagerJobsDashJobCards"),
    ),
    "bilibili": (
        ("GET", r"api\.bilibili\.com/x/web-interface/(?:view|popular|search/type)"),
        ("GET", r"api\.bilibili\.com/x/player/v2"),
        ("GET", r"[a-z0-9-]+\.hdslb\.com/bfs/(?:ai_)?subtitle/[A-Za-z0-9_./-]+"),
    ),
}


def check(site: str, method: str, path: str) -> str:
    """Refuse a request that is not on the list. Returns the full address. `path` starts with / or https://"""
    parts = urlsplit(path)
    own = path.startswith("/") and not path.startswith("//") and not parts.scheme and not parts.netloc
    other = parts.scheme == "https" and parts.netloc and parts.netloc == parts.hostname
    if not (own or other) or "\\" in path or ".." in parts.path:
        raise ReachError(BAD_INPUT, "Request refused: the address is not permitted")
    if not any(method == m and re.fullmatch(p, parts.netloc + parts.path) for m, p in RULES[site]):
        raise ReachError(BAD_INPUT, "Request refused: it is not on the read-only list")
    return ORIGINS[site] + path if own else path


def resolver_rules(site: str, *, login: bool = False, extension: bool = False) -> str:
    """Chromium --host-resolver-rules value: no DNS result for a host that is not on the list."""
    hosts = HOSTS[site] + (LOGIN_HOSTS if login else ()) + (("127.0.0.1",) if extension else ())
    return " , ".join(["MAP * ~NOTFOUND", *(f"EXCLUDE {h}" for h in hosts)])
