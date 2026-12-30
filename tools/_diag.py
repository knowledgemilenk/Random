import json, os, sys, tempfile, time
sys.path.insert(0, os.getcwd())
os.environ["LOCALAPPDATA"], real = tempfile.mkdtemp(), os.environ["LOCALAPPDATA"]
from safereach import browser, engine, replica
if sys.argv[1] == "cloak":
    exe = os.path.join(real, "safereach", "browsers", f"cloak-{engine.CLOAK_VERSION}", "chrome.exe")
else:
    exe = engine.executable("chrome")
E = str(replica.EXTENSION)
def raw(b, m, p):
    keep = {}
    class D(dict):
        def pop(s, k, d=None):
            v = dict.pop(s, k, d); keep["r"] = v; return v
    b._replies = D(b._replies)
    try: b.call(m, p, timeout=30)
    except Exception as x: return str(x), (keep.get("r") or {}).get("error")
    return "OK", keep["r"].get("result")
for label, drop, add, path in (
    ("base", [], [], E), ("posix path", [], [], replica.EXTENSION.as_posix()),
    ("headful", ["--headless=new"], [], E),
    ("no disable-background", ["--disable-background-networking", "--disable-component-update", "--disable-sync"], [], E),
    ("load-extension", [], [f"--load-extension={E}", f"--disable-extensions-except={E}"], None)):
    args = [a for a in engine.arguments(sys.argv[1], "reddit", extension=True) if a not in drop]
    b = browser.Browser(exe, add + args, "reddit")
    if path: print(label, raw(b, "Extensions.loadUnpacked", {"path": path}), flush=True)
    time.sleep(2)
    print("   targets", [(t["type"], t["url"][:80]) for t in b.call("Target.getTargets")["targetInfos"]], flush=True)
    b.close()
