"""Audit the parts that this tool uses. Exit code 1 = a check failed.

    python tools/audit.py                    code, packages, Python, SBOM, and the selected browser
    python tools/audit.py --browser chrome   the same, for Chrome
    python tools/audit.py --browser none     without a browser check

Sources: Chrome version history (Google) and the CISA list of exploited vulnerabilities.
"""

import argparse
import ast
import datetime
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from safereach import engine  # noqa: E402
from safereach.errors import ReachError  # noqa: E402

CHROME_API = ("https://versionhistory.googleapis.com/v1/chrome/platforms/win64/channels/stable/versions/all/releases"
              "?filter=endtime=none&pageSize=50")
KEV = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
CLOAK_BUILT = "2026-05-21"  # file date of chrome.dll in the archive
PYTHON_END = {(3, 11): "2027-10-31", (3, 12): "2028-10-31", (3, 13): "2029-10-31", (3, 14): "2030-10-31"}
failed = False


def report(ok: bool, name: str, detail: str) -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")


def get(url: str):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def code() -> None:
    foreign, unsafe = set(), []
    for path in (ROOT / "safereach").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                foreign |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                foreign.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                unsafe.append(path.name)
            elif isinstance(node, ast.keyword) and node.arg == "shell":
                unsafe.append(path.name)
    foreign -= {*sys.stdlib_module_names, "safereach"}
    report(not foreign, "third-party packages", ", ".join(sorted(foreign)) or "none")
    report(not unsafe, "eval, exec or shell in the code", ", ".join(unsafe) or "none")


def replica() -> None:
    """The npm packages of the replica method, against the npm vulnerability list."""
    npm = shutil.which("npm")
    if not npm:
        return report(False, "replica packages", "npm is not installed, so there was no check")
    done = subprocess.run([npm, "audit", "--package-lock-only", "--json"], cwd=ROOT / "replica", timeout=90,
                          capture_output=True, text=True, encoding="utf-8")
    try:
        data = json.loads(done.stdout)
        count, total = data["metadata"]["vulnerabilities"]["total"], data["metadata"]["dependencies"]["total"]
    except (ValueError, KeyError):
        return report(False, "replica packages", "npm audit did not finish")
    report(count == 0, "replica packages", f"{total} packages, {count} known vulnerabilities")


def python() -> None:
    end = PYTHON_END.get(sys.version_info[:2])
    ok = bool(end) and datetime.date.today().isoformat() <= end
    report(ok, "Python", f"{sys.version.split()[0]}, security support until {end or 'unknown'}")


def chrome_version() -> str:
    exe = Path(engine.executable("chrome"))
    if sys.platform == "win32":  # chrome.exe has no --version output on Windows; use its version folder
        found = [p.name for p in exe.parent.iterdir() if re.fullmatch(r"\d+(\.\d+){3}", p.name)]
        return max(found, key=lambda v: [int(n) for n in v.split(".")])
    text = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=20).stdout
    return re.search(r"\d+(\.\d+){3}", text)[0]


def browser(name: str) -> None:
    current = max(get(CHROME_API)["releases"], key=lambda r: r["fraction"])["version"]  # what most users have
    version = engine.CLOAK_VERSION if name == "cloak" else chrome_version()
    behind = int(current.split(".")[0]) - int(version.split(".")[0])
    report(behind <= 1, f"{name} version", f"{version}; current Chrome is {current} ({max(behind, 0)} major versions behind)")
    if name == "cloak":
        rows = [v["cveID"] for v in get(KEV)["vulnerabilities"]
                if "chrom" in v["product"].lower() and v["dateAdded"] > CLOAK_BUILT
                and v["cveID"].split("-")[1] >= CLOAK_BUILT[:4]]
        report(not rows, "exploited Chromium vulnerabilities published after this build",
               f"{len(rows)}: {', '.join(rows)}" if rows else "none")
        report(False, "cloak source code", "closed: no person can fully audit it")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=(*engine.BROWSERS, "none"), default=engine.selected())
    args = parser.parse_args()
    code()
    replica()
    python()
    result = subprocess.run([sys.executable, str(ROOT / "tools/sbom.py"), "--check"], capture_output=True, text=True)
    report(result.returncode == 0, "SBOM", (result.stdout or result.stderr).strip())
    if args.browser != "none":
        try:
            browser(args.browser)
        except (OSError, ValueError, KeyError, TypeError, IndexError, ReachError) as exc:
            report(False, f"{args.browser} check", f"could not finish ({type(exc).__name__})")
    raise SystemExit(failed)
