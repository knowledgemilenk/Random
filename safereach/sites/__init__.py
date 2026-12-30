"""Site functions. Each one gets an open Browser and returns a list of plain rows.

The addresses, operation names and reply formats come from OpenCLI 2.0.3
(https://github.com/jackwener/opencli, Apache-2.0). See NOTICE.
"""

import json

from ..errors import BLOCKED, NEED_LOGIN, NOT_FOUND, RATE_LIMITED, SITE_CHANGED, ReachError


def json_reply(reply: dict, what: str):
    """Change a site reply to data, or to the correct error."""
    status, text = reply["status"], reply["text"]
    head = text.lstrip()[:2000].lower()
    if status == 429:
        raise ReachError(RATE_LIMITED, f"{what}: the site reported a rate limit")
    if "blocked by network security" in text.lower() or "captcha" in head:
        raise ReachError(BLOCKED, f"{what}: the site blocked the request")
    if status == 401:
        raise ReachError(NEED_LOGIN, f"{what}: the site wants a login")
    if status == 403:
        raise ReachError(BLOCKED, f"{what}: the site refused the request (HTTP 403)")
    if status == 404:
        raise ReachError(NOT_FOUND, f"{what}: not found")
    if status != 200:
        raise ReachError(SITE_CHANGED, f"{what}: the site replied with HTTP {status}")
    try:
        return json.loads(text)
    except ValueError:
        raise ReachError(SITE_CHANGED, f"{what}: the reply is not JSON") from None


def dig(value, *keys):
    """value[k1][k2]..., or None when a part is missing."""
    for key in keys:
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and isinstance(key, int) and key < len(value):
            value = value[key]
        else:
            return None
    return value
