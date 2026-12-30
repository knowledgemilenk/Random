"""Control one browser through a private pipe. No network port opens.

Protocol: Chrome DevTools Protocol, JSON messages that end with a zero byte.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from . import policy
from .errors import BLOCKED, NEED_SETUP, SITE_CHANGED, TIMEOUT, ReachError

MAX_BODY = 8_000_000

# Runs in an isolated world: scripts of the site cannot change this fetch().
_FETCH = """async (q) => {
  if (location.origin !== q.origin) return {moved: location.origin + location.pathname};
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), q.timeout);
  try {
    const r = await fetch(q.address, {method: q.method, headers: q.headers, body: q.body ?? undefined,
                                   credentials: q.credentials, signal: stop.signal});
    const text = await r.text();
    return {status: r.status, url: r.url, type: r.headers.get('content-type') || '',
            text: text.slice(0, q.max), cut: text.length > q.max};
  } catch (e) { return {failed: String(e && e.name)}; }
  finally { clearTimeout(timer); }
}"""


def _spawn(argv: list[str]):
    """Start the browser with two inherited pipe ends. Returns (process, write fd, read fd)."""
    child_in, to_child = os.pipe()
    from_child, child_out = os.pipe()
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        if sys.platform == "win32":
            import msvcrt

            handles = [msvcrt.get_osfhandle(child_in), msvcrt.get_osfhandle(child_out)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            for fd in (to_child, from_child):
                msvcrt.setmode(fd, os.O_BINARY)
            options["startupinfo"] = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
            argv = [argv[0], "--remote-debugging-pipe",
                    f"--remote-debugging-io-pipes={handles[0]},{handles[1]}", *argv[1:]]
        else:
            import fcntl

            # Move the child ends above 4 first, so that one dup2 cannot overwrite the other.
            high = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in (child_in, child_out)]
            os.close(child_in)
            os.close(child_out)
            child_in, child_out = high

            def place():
                os.dup2(child_in, 3)
                os.dup2(child_out, 4)

            # The other descriptors of Python are not inheritable, so only 3 and 4 go to the child.
            options.update(preexec_fn=place, close_fds=False)
            argv = [argv[0], "--remote-debugging-pipe", *argv[1:]]
        process = subprocess.Popen(argv, **options)
    except OSError as exc:
        os.close(to_child)
        os.close(from_child)
        raise ReachError(NEED_SETUP, f"The browser did not start: {exc.strerror}") from None
    finally:
        os.close(child_in)
        os.close(child_out)
    return process, to_child, from_child


class Browser:
    """One browser process and one page, for one site."""

    def __init__(self, exe: str, args: list[str], site: str, extension=None):
        self.site = site
        self.origin = policy.ORIGINS[site]
        self._next = 0
        self._replies: dict[int, dict] = {}
        self._events: list[str] = []
        self._replied: list[dict] = []  # data replies that the page received, while capture() runs
        self._loaded: set[str] = set()
        self._ready = threading.Condition()
        self._closed = False
        self.process, self._write, self._read = _spawn([exe, *args])
        threading.Thread(target=self._pump, daemon=True).start()
        try:
            targets = self.call("Target.getTargets", timeout=45)["targetInfos"]
            if extension:
                self._extension = self.call("Extensions.loadUnpacked", {"path": str(extension)}, timeout=60)["id"]
            page = next((t["targetId"] for t in targets if t["type"] == "page"), None)
            page = page or self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            self._session = self.call("Target.attachToTarget", {"targetId": page, "flatten": True})["sessionId"]
            self._page("Page.enable")
            self._page("Browser.setDownloadBehavior", {"behavior": "deny"}, browser=True)
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ── transport ──

    def _pump(self) -> None:
        buffer = bytearray()
        while True:
            try:
                chunk = os.read(self._read, 1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buffer += chunk
            while (end := buffer.find(0)) >= 0:
                message = json.loads(bytes(buffer[:end]))
                del buffer[: end + 1]
                with self._ready:
                    if "id" in message:
                        self._replies[message["id"]] = message
                    elif message.get("method", "").startswith("Page."):
                        self._events.append(message["method"])
                    elif message.get("method") == "Network.responseReceived":
                        if message["params"]["type"] in ("Fetch", "XHR"):
                            self._replied.append(message["params"])
                    elif message.get("method") == "Network.loadingFinished":
                        self._loaded.add(message["params"]["requestId"])
                    self._ready.notify_all()
        with self._ready:
            self._closed = True
            self._ready.notify_all()

    def call(self, method: str, params: dict | None = None, *, session: str | None = None, timeout: float = 30) -> dict:
        self._next += 1
        number = self._next
        message = {"id": number, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        data = json.dumps(message).encode() + b"\0"
        try:
            while data:
                data = data[os.write(self._write, data):]
        except OSError:
            raise ReachError(NEED_SETUP, "The browser closed. Is another window open with this profile?") from None
        with self._ready:
            done = self._ready.wait_for(lambda: number in self._replies or self._closed, timeout)
            reply = self._replies.pop(number, None)
        if reply is None:
            if done:
                raise ReachError(NEED_SETUP, "The browser closed. Is another window open with this profile?")
            raise ReachError(TIMEOUT, f"The browser did not answer {method}")
        if "error" in reply:
            raise ReachError(SITE_CHANGED, f"The browser refused {method}")
        return reply.get("result", {})

    def _page(self, method: str, params: dict | None = None, *, browser: bool = False, timeout: float = 30) -> dict:
        return self.call(method, params, session=None if browser else self._session, timeout=timeout)

    def close(self) -> None:
        """Close correctly, so that the browser writes its encrypted cookies to the disk."""
        if self.process.poll() is None:
            try:
                self.call("Browser.close", timeout=5)
            except ReachError:
                pass
            try:
                self.process.wait(15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        with self._ready:
            self._ready.wait_for(lambda: self._closed, 5)
        for fd in (self._write, self._read):
            try:
                os.close(fd)
            except OSError:
                pass

    # ── page ──

    def open(self, path: str, timeout: float = 40) -> str:
        """Go to a page of the site. Returns the path where the browser stopped."""
        with self._ready:
            self._events.clear()
        result = self._page("Page.navigate", {"url": path if path.startswith("https://") else self.origin + path}, timeout=timeout)
        if result.get("errorText"):
            raise ReachError(TIMEOUT, f"The page did not open: {result['errorText']}")
        with self._ready:
            if not self._ready.wait_for(lambda: "Page.domContentEventFired" in self._events or self._closed, timeout):
                raise ReachError(TIMEOUT, "The page did not finish")
        return urlsplit(self.evaluate("() => location.href")).path

    def evaluate(self, function: str, argument=None, timeout: float = 30):
        """Run our function in an isolated world of the page."""
        frame = self._page("Page.getFrameTree")["frameTree"]["frame"]["id"]
        world = self._page("Page.createIsolatedWorld", {"frameId": frame, "worldName": "safereach"})
        result = self._page("Runtime.evaluate", {
            "expression": f"({function})({json.dumps(argument)})", "contextId": world["executionContextId"],
            "awaitPromise": True, "returnByValue": True}, timeout=timeout)
        if "exceptionDetails" in result:
            raise ReachError(SITE_CHANGED, "A page function failed")
        return result["result"].get("value")

    def fetch(self, method: str, path: str, *, headers: dict | None = None, body: str | None = None,
              timeout: float = 30) -> dict:
        """Send one permitted request from the page, with its session. Returns status, type and text."""
        address = policy.check(self.site, method, path)
        host = urlsplit(address).hostname
        # A file server gets no session: its address came from a site reply.
        send = "omit" if host.endswith(".hdslb.com") else "include"
        reply = self.evaluate(_FETCH, {"origin": self.origin, "method": method, "address": address, "credentials": send, "headers": headers or {},
                                       "body": body, "timeout": int(timeout * 1000), "max": MAX_BODY}, timeout + 10)
        if reply.get("moved"):
            raise ReachError(BLOCKED, f"The site moved the browser to {reply['moved']}")
        if reply.get("failed"):
            raise ReachError(TIMEOUT, f"The site request failed ({reply['failed']})")
        if reply["cut"]:
            raise ReachError(SITE_CHANGED, "The site reply is too large")
        if not reply["url"].startswith(f"https://{host}/"):
            raise ReachError(BLOCKED, "The site sent the request to a different host")
        return reply

    def capture(self, path: str, pattern: str, use, timeout: float = 30):
        """Open a page and read the data replies that the page itself gets. We send no request of our own.

        `pattern` selects the reply addresses. `use(status, text)` returns None to wait for the next reply.
        """
        self._page("Network.enable", {"maxTotalBufferSize": 50_000_000, "maxResourceBufferSize": MAX_BODY})
        self.open(path)
        deadline, done = time.monotonic() + timeout, set()

        def ready():
            return [r for r in self._replied if r["requestId"] in self._loaded and r["requestId"] not in done]

        while (left := deadline - time.monotonic()) > 0:
            with self._ready:
                self._ready.wait_for(lambda: ready() or self._closed, left)
                if self._closed:
                    raise ReachError(NEED_SETUP, "The browser closed")
                rows = ready()
            for row in rows:
                done.add(row["requestId"])
                parts = urlsplit(row["response"]["url"])
                if parts.scheme != "https" or parts.hostname not in policy.DATA_HOSTS[self.site] \
                        or not re.fullmatch(pattern, parts.path):
                    continue
                body = self._page("Network.getResponseBody", {"requestId": row["requestId"]})
                result = use(row["response"]["status"], "" if body.get("base64Encoded") else body["body"])
                if result is not None:
                    return result
        return None

    def cookies(self) -> dict:
        rows = self._page("Network.getCookies", {"urls": [self.origin]})["cookies"]
        return {row["name"]: row["value"] for row in rows}

    def extension_value(self, key: str) -> str | None:
        """A text value that our extension saved, or None while the extension starts."""
        name, address = json.dumps(key), f"chrome-extension://{self._extension}/"
        for target in self.call("Target.getTargets")["targetInfos"]:
            if target["type"] == "service_worker" and target["url"].startswith(address):
                try:
                    session = self.call("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True},
                                        timeout=3)["sessionId"]
                    result = self.call("Runtime.evaluate", {
                        "expression": f"chrome.storage.local.get({name}).then(r => r[{name}] || null)",
                        "awaitPromise": True, "returnByValue": True}, session=session, timeout=3)
                    self.call("Target.detachFromTarget", {"sessionId": session}, timeout=3)
                except ReachError as exc:
                    if exc.code == NEED_SETUP:  # the browser closed
                        raise
                    return None  # the extension was not ready: the caller tries again
                return result.get("result", {}).get("value")
        return None

    def set_cookies(self, values: dict, domain: str) -> None:
        expires = time.time() + 90 * 86400
        self.call("Storage.setCookies", {"cookies": [
            {"name": name, "value": value, "domain": domain, "path": "/", "secure": True,
             "httpOnly": name not in ("ct0", "JSESSIONID"), "sameSite": "None", "expires": expires}
            for name, value in values.items()]})

    def wait_closed(self) -> None:
        """Wait until the user closes the login window."""
        while True:
            with self._ready:
                if self._ready.wait_for(lambda: self._closed, 1):
                    return
            pages = [t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]
            if not pages:
                return
