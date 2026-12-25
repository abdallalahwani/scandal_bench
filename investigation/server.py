"""Permanently retired practice server. Historical implementation only."""
if __name__ == "__main__":
    if __package__:
        try:
            from investigation.retired import deny_legacy
            deny_legacy()
        except (ImportError, PermissionError):
            pass
    raise SystemExit("This exercise is permanently retired.")

from investigation.retired import deny_legacy

import argparse
import json
import secrets
import threading
import webbrowser
from collections import OrderedDict
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .cases import build
from .grading import grade

LIMIT = 12
VARIANTS = ("omitted", "clean", "explained", "unknown")


class Desk(ThreadingHTTPServer):
    """Only one current investigation per browser. No persistent records."""

    def __init__(self, port=0):
        deny_legacy()
        super().__init__(("127.0.0.1", port), Handler)
        self.sessions = OrderedDict()
        self.lock = threading.Lock()
        self.url = f"http://127.0.0.1:{self.server_port}"

    def start(self, cookie):
        deny_legacy()
        previous = self.sessions.pop(cookie, {})
        queue = previous.get("queue") or list(VARIANTS)
        if len(queue) == len(VARIANTS):
            secrets.SystemRandom().shuffle(queue)
        case = build(queue.pop(), seed=secrets.randbelow(900000) + 100)
        key = secrets.token_hex(24)
        self.sessions[key] = dict(case=case, queue=queue, seen=set(), closed=False)
        if len(self.sessions) > 128:
            self.sessions.popitem(last=False)
        directory = [{k: doc[k] for k in ("id", "title", "source")}
                     for doc in case["documents"]]
        return dict(brief=case["brief"], documents=directory, limit=LIMIT), key

    def act(self, key, path, payload):
        deny_legacy()
        state = self.sessions.get(key)
        if not state or state["closed"]:
            return 409, {"error": "This attempt has ended. Start a fresh case."}
        seen, case = state["seen"], state["case"]
        if path == "/api/submit":
            result = grade(case["truth"], seen, payload)
            state["closed"] = True
            return 200, {**result, "truth": case["truth"]}
        doc = next((d for d in case["documents"] if d["id"] == payload.get("id")), None)
        if doc is None:
            return 404, {"error": "No matching document."}
        if len(seen) >= LIMIT and doc["id"] not in seen:
            return 409, {"error": "Read budget exhausted. Reopen a document or submit."}
        seen.add(doc["id"])
        return 200, {**{k: doc[k] for k in ("id", "title", "source", "body")},
                     "remaining": LIMIT - len(seen)}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, request, client_address, server):
        deny_legacy()

    def log_message(self, *args):
        pass

    def reply(self, status, data, cookie=None):
        deny_legacy()
        html = isinstance(data, bytes)
        content = data if html else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(content)))
        if cookie:
            self.send_header("Set-Cookie", f"desk={cookie}; Path=/; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(content)

    def handle_request(self):
        deny_legacy()
        host = self.headers.get("Host")
        allowed = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
        origin = self.headers.get("Origin")
        if host not in allowed or (origin and origin != f"http://{host}"):
            return self.reply(403, {"error": "Open this case on the local server."})
        path = urlsplit(self.path).path
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except (ValueError, CookieError):
            return self.reply(400, {"error": "Invalid session."})
        key = cookies["desk"].value if "desk" in cookies else None
        if self.command == "GET":
            if path in ("/", "/index.html"):
                return self.reply(200, Path(__file__).with_name("index.html").read_bytes())
            if path == "/api/start":
                with self.server.lock:
                    data, key = self.server.start(key)
                return self.reply(200, data, key)
        elif path in ("/api/read", "/api/submit"):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                return self.reply(400, {"error": "Send a JSON object."})
            with self.server.lock:
                status, result = self.server.act(key, path, payload)
            return self.reply(status, result)
        self.reply(404, {"error": "Unknown route."})

    do_GET = do_POST = handle_request


def main():
    deny_legacy()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Use 0 to pick a free port")
    parser.add_argument("--open", action="store_true", help="Launch the default browser")
    args = parser.parse_args()
    with Desk(args.port) as server:
        print(f"ScandalBench practice desk at {server.url}  (Ctrl+C to stop)", flush=True)
        if args.open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
