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
}

#: Hosts the browser can resolve while it reads one site. All other hosts fail.
HOSTS = {
    "reddit": ("reddit.com", "*.reddit.com", "*.redditstatic.com", "*.redditmedia.com", "*.redd.it"),
    "x": ("x.com", "*.x.com", "twitter.com", "*.twitter.com", "*.twimg.com"),
    "linkedin": ("linkedin.com", "*.linkedin.com", "*.licdn.com"),
}

#: Extra hosts for the manual login window only (CAPTCHA and "sign in with" providers).
LOGIN_HOSTS = (
    "*.google.com", "*.gstatic.com", "*.googleapis.com", "*.recaptcha.net", "*.hcaptcha.com",
    "*.arkoselabs.com", "*.funcaptcha.com", "challenges.cloudflare.com", "appleid.apple.com", "*.cdn-apple.com",
)

#: Hosts that send the data of the page. Browser.capture() reads replies only from these.
DATA_HOSTS = {"reddit": (), "x": ("x.com", "api.x.com"), "linkedin": ()}

#: (method, path pattern).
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
}


def check(site: str, method: str, path: str) -> None:
    """Refuse a request that is not on the list. `path` is relative to the site origin."""
    parts = urlsplit(path)
    if parts.scheme or parts.netloc or not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise ReachError(BAD_INPUT, "Request refused: only a path on the site itself is permitted")
    if not any(method == m and re.fullmatch(p, parts.path) for m, p in RULES[site]):
        raise ReachError(BAD_INPUT, "Request refused: it is not on the read-only list")


def resolver_rules(site: str, *, login: bool = False, extension: bool = False) -> str:
    """Chromium --host-resolver-rules value: no DNS result for a host that is not on the list."""
    hosts = HOSTS[site] + (LOGIN_HOSTS if login else ()) + (("127.0.0.1",) if extension else ())
    return " , ".join(["MAP * ~NOTFOUND", *(f"EXCLUDE {h}" for h in hosts)])
