"""The two browsers: where they are, how to install CloakBrowser, and the start options."""

import hashlib
import os
import secrets
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from . import policy, store
from .errors import NEED_SETUP, ReachError

DEFAULT = "cloak"
BROWSERS = ("cloak", "chrome")

# Fixed version and hash. The hash comes from the vendor's SHA256SUMS file. We checked the
# Ed25519 signature of that file when we added it. A different file does not install.
CLOAK_VERSION = "146.0.7680.177.5"
CLOAK_URL = f"https://cloakbrowser.dev/chromium-v{CLOAK_VERSION}/cloakbrowser-windows-x64.zip"
CLOAK_SHA256 = "b213795cb32c3169f766c74ce1d0275fc89d3df256de39c04da7fb4c23b7fdbe"

CLOAK_WARNING = (
    f"The browser is CloakBrowser {CLOAK_VERSION}: closed source, and based on an old Chromium that does not have "
    "the newest security fixes. Use secondary accounts only. To change: safereach setup --browser chrome"
)


def selected() -> str:
    name = store.load("settings").get("browser", DEFAULT)
    return name if name in BROWSERS else DEFAULT


def _cloak_dir() -> Path:
    return store.root() / "browsers" / f"cloak-{CLOAK_VERSION}"


def executable(name: str) -> str:
    if name == "cloak":
        path = _cloak_dir() / "chrome.exe"
        if path.is_file():
            return str(path)
        raise ReachError(NEED_SETUP, "CloakBrowser is not installed. The user must run: safereach setup")
    if sys.platform == "win32":
        bases = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        found = [Path(b) / "Google/Chrome/Application/chrome.exe" for b in bases if b]
        path = next((str(p) for p in found if p.is_file()), None)
    else:
        path = next(filter(None, map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium"))), None)
    if not path:
        raise ReachError(NEED_SETUP, "Google Chrome is not installed")
    return path


def install_cloak(progress=lambda message: None) -> None:
    if sys.platform != "win32":
        raise ReachError(NEED_SETUP, "This tool installs CloakBrowser on Windows only. Use --browser chrome")
    target = _cloak_dir()
    if (target / "chrome.exe").is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "cloak.zip"
        progress("Download of CloakBrowser (562 MB) started")
        with urllib.request.urlopen(CLOAK_URL, timeout=60) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
        progress("Check of the SHA-256 hash")
        unpack_verified(archive, CLOAK_SHA256, Path(tmp) / "x")
        os.replace(Path(tmp) / "x", target)


def unpack_verified(archive: Path, sha256: str, dest: Path) -> None:
    """Extract only after the hash agrees."""
    with open(archive, "rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != sha256:
        raise ReachError(NEED_SETUP, "The downloaded file does not have the correct SHA-256 hash. Nothing was installed")
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(dest)


def _seed(profile: Path) -> str:
    """One fixed CloakBrowser device number for each profile, so that the account sees one device."""
    path = profile / ".device-seed"
    if not path.is_file():
        path.write_text(str(10_000 + secrets.randbelow(90_000)), "ascii")
    return path.read_text("ascii").strip()


def arguments(name: str, site: str, *, login: bool = False, show: bool = False,
              extension: bool = False) -> list[str]:
    """Start options. The Chromium sandbox stays on: there is no option to disable it."""
    profile = store.profile(site)
    args = [
        f"--user-data-dir={profile}",
        f"--host-resolver-rules={policy.resolver_rules(site, login=login, extension=extension)}",
        "--no-proxy-server",  # a proxy would resolve names itself and go around the host list
        "--enable-unsafe-extension-debugging" if extension else "--disable-extensions",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-domain-reliability",
        "--no-pings",
        "--no-first-run",
        "--no-default-browser-check",
        "--lang=en-US",
    ]
    if name == "cloak":
        args += [f"--fingerprint={_seed(profile)}", "--fingerprint-platform=windows"]
    if not (login or show):
        args += ["--headless=new", "--window-size=1366,768"]
    return args + ["about:blank"]
