"""Private data folder, settings, one lock for each site, and the request rate."""

import contextlib
import json
import os
import sys
import time
from pathlib import Path

from .errors import BUSY, RATE_LIMITED, ReachError

MIN_INTERVAL = 10.0
COOLDOWN = 3600.0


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


def pace(site: str) -> None:
    """Keep a minimum time between commands. Stop during a cooldown. Call with the lock held."""
    state = load(f"rate-{site}")
    now = time.time()
    left = state.get("cooldown_until", 0) - now
    if left > 0:
        raise ReachError(RATE_LIMITED, f"{site} is paused for {int(left) + 1} more seconds. Do not retry before that")
    wait = MIN_INTERVAL - (now - state.get("last", 0))
    if 0 < wait <= MIN_INTERVAL:
        time.sleep(wait)
    save(f"rate-{site}", {"last": time.time()})


def cool_down(site: str) -> None:
    save(f"rate-{site}", {"last": time.time(), "cooldown_until": time.time() + COOLDOWN})
