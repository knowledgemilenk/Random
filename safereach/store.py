"""Private data folder, settings, one lock for each site, and the request rate."""

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .errors import BAD_INPUT, BUSY, RATE_LIMITED, ReachError

MIN_INTERVAL = 10.0
COOLDOWN = 3600.0
MAX_BYPASS = 86400


def root() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ["LOCALAPPDATA"])
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    folder = base / "safereach"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def profile(site: str) -> Path:
    """One browser profile for each site, so that one site never shares a session with another."""
    folder = root() / "profiles" / site
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def load(name: str) -> dict:
    try:
        data = json.loads((root() / f"{name}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(name: str, data: dict) -> None:
    path = root() / f"{name}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def lock(site: str):
    """One command at a time for each site. The system releases the lock if the process stops."""
    with open(root() / f"{site}.lock", "a+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ReachError(BUSY, f"Another safereach command uses {site} now") from None
        try:
            yield
        finally:
            if sys.platform == "win32":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def environment() -> dict:
    """The variables for a program that we start, without those that can change what Node.js or gh loads."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("OPENCLI_", "NODE_", "GH_HOST", "GH_DEBUG"))}


def seconds(text: str) -> int:
    """30s, 1m, 2h or 1d as seconds."""
    match = re.fullmatch(r"([1-9][0-9]{0,5})([smhd])", text.strip().lower())
    value = int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]] if match else 0
    if not 0 < value <= MAX_BYPASS:
        raise ReachError(BAD_INPUT, "Write --bypass as 30s, 1m or 1h. The maximum is 24h")
    return value


def pace(site: str, bypass: int = 0) -> None:
    """Keep a minimum time between commands. Stop during a pause. Call with the lock held.

    `bypass` (seconds): from now until that time, ignore the pause of this site.
    """
    state = load(f"rate-{site}")
    now = time.time()
    if bypass:
        state["bypass_until"] = now + bypass
    left = state.get("cooldown_until", 0) - now
    if left > 0 and not now < state.get("bypass_until", 0) <= now + MAX_BYPASS:
        raise ReachError(RATE_LIMITED, f"{site} is paused for {int(left) + 1} more seconds. Do not retry before that. "
                                       "Only if the user asks for it: add --bypass 10m")
    wait = MIN_INTERVAL - (now - state.get("last", 0))
    if 0 < wait <= MIN_INTERVAL:
        time.sleep(wait)
    save(f"rate-{site}", {**state, "last": time.time()})


def cool_down(site: str) -> None:
    save(f"rate-{site}", {**load(f"rate-{site}"), "last": time.time(), "cooldown_until": time.time() + COOLDOWN})
