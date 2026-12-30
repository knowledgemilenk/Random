import json, os, sys, time
sys.path.insert(0, os.environ.get("SRC", os.getcwd()))
from safereach import engine, policy, store
from safereach.browser import Browser
mode, page = sys.argv[1], sys.argv[2]
os.environ["XDG_DATA_HOME"] = os.environ["LOCALAPPDATA"] = os.path.join(os.environ.get("RUNNER_TEMP", os.environ.get("TMPD","")), "d-" + mode + page.strip("/")[:3])
exe = sys.argv[3]
args = engine.arguments("cloak", "x")
if os.environ.get("TMPD"):
    args = ["--no-sandbox"] + [f"--proxy-server={os.environ['HTTPS_PROXY']}" if a == "--no-proxy-server" else a.replace("--host-resolver-rules=", "--host-rules=") for a in args]
if mode == "open":
    args = [a for a in args if not a.startswith("--host-r")]
with Browser(exe, args, "x") as b:
    seen = []
    keep = b._replied.append
    t = time.time()
    try: print(mode, page, "capture:", b.capture(page, r".*/graphql/.*", lambda s, x: seen.append((s, len(x), x[:90])), 15))
    except Exception as e: print(type(e).__name__, e)
    print(seen)
    print([(r["type"], r["response"]["status"], r["response"]["url"][:110], r["requestId"] in b._loaded) for r in b._replied][:20])
    print(json.dumps(b.evaluate("()=>[location.href, document.title, document.body.innerText.slice(0,300), performance.getEntriesByType('resource').length]")))
