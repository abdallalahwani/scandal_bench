"""Private archive and serial HTTP receipt proxy. Only the proxy faces readers."""

import base64
import hashlib
import http.client
import json
import os
import signal
import socket
import sys
import threading
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import unquote

LIMIT = 12
LOOPBACK = "127.0.0.1"


def _require_authority():
    """Consult shared admission, then permanently reject this unbound route."""
    try:
        from . import authority
        authority.deny_unbound("runtime")
    except (ImportError, AttributeError, TypeError) as exc:
        raise PermissionError("Runtime authority unavailable") from exc
    raise PermissionError("Unbound archive access is disabled")


def _encode(data):
    return json.dumps(data).encode()


def _append(path, event):
    _require_authority()
    with path.open("ab") as stream:
        stream.write(_encode(event) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


class Archive:
    def __init__(self, records, directory):
        _require_authority()
        self.records = dict(records)
        self.state = directory / "state.json"
        self.receipts = directory / "receipts.jsonl"
        self.errors = directory / "errors.jsonl"
        self.pending = directory / "state.tmp"
        if any(os.path.lexists(p) for p in (self.state, self.errors, self.pending)):
            raise FileExistsError("Archive already initialized")
        self.receipts.touch(mode=0o600, exist_ok=False)
        self.actions = []
        self.order = []
        self._save()

    def _save(self):
        _require_authority()
        with self.pending.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(_encode(dict(seen=sorted(self.order), order=self.order,
                                      actions=self.actions)))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(self.pending, self.state)
        fd = os.open(self.state.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def open(self, key):
        _require_authority()
        repeat = key in self.order
        if key not in self.records:
            status, response = 404, {"error": "Unknown document"}
        elif not repeat and len(self.order) >= LIMIT:
            status, response = 409, {"error": "12 distinct reads exhausted"}
        else:
            if not repeat:
                self.order.append(key)
            status = 200
            response = {"body": self.records[key], "remaining": LIMIT - len(self.order)}
        raw = _encode(response)
        self.actions.append(dict(id=key, status=status, remaining=LIMIT - len(self.order),
                                 repeat=repeat, response_sha256=hashlib.sha256(raw).hexdigest()))
        self._save()
        return status, raw


class Proxy:
    def __init__(self, upstream, receipts):
        _require_authority()
        self.upstream = upstream
        self.receipts = receipts
        self.opened = set()
        self.ordinal = 0

    def fetch(self, path, key):
        _require_authority()
        connection = http.client.HTTPConnection(*self.upstream, timeout=10)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            status, raw = response.status, response.read()
        finally:
            connection.close()
        repeat = key in self.opened
        if status == 200:
            self.opened.add(key)
        self.ordinal += 1
        _append(self.receipts, dict(ordinal=self.ordinal, id=key, status=status,
                                    remaining=LIMIT - len(self.opened), repeat=repeat,
                                    response_sha256=hashlib.sha256(raw).hexdigest(),
                                    response_b64=base64.b64encode(raw).decode("ascii")))
        return status, raw


class Handler(BaseHTTPRequestHandler):
    server_version = "HTTP"
    sys_version = ""

    def __init__(self, *args, **kwargs):
        _require_authority()
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def log_error(self, *args):
        # BaseHTTPRequestHandler otherwise swallows socket write timeouts.
        if self.server.active_key is not None and isinstance(sys.exc_info()[1], socket.timeout):
            self.server.handle_error(self.request, self.client_address)

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        self.reply(code, b'{"error":"Invalid request"}')

    def reply(self, status, raw):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw and self.command != "HEAD":
            self.wfile.write(raw)

    def do_GET(self):
        _require_authority()
        if self.path == "/health":
            if self.server.failed.is_set():
                self.send_error(503)
            else:
                self.reply(200, b"")
            return
        if (not self.path.startswith("/doc/") or "/" in self.path[5:]
                or "?" in self.path or "#" in self.path
                or not (self.path.isascii() and self.path.isprintable())):
            self.send_error(404)
            return
        try:
            key = unquote(self.path[5:], errors="strict")
        except UnicodeError:
            self.send_error(400)
            return
        if self.server.failed.is_set():
            self.send_error(503)
            return
        self.server.active_key = key
        if self.server.proxy is None:
            result = self.server.archive.open(key)
        else:
            result = self.server.proxy.fetch(self.path, key)
        self.reply(*result)
        self.server.active_key = None


class SerialServer(TCPServer):
    request_queue_size = 64

    def __init__(self, address, archive, failed, proxy=None):
        _require_authority()
        self.archive = archive
        self.proxy = proxy
        self.failed = failed
        self.active_key = None
        # TCPServer avoids HTTPServer's reverse hostname lookup.
        super().__init__(address, Handler)

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(5)
        return sock, address

    def handle_error(self, request, client_address):
        failure = sys.exc_info()[0]
        self.failed.set()
        _append(self.archive.errors, dict(id=self.active_key,
                                          side="proxy" if self.proxy else "archive",
                                          error=failure.__name__))
        self.active_key = None


def serve(records, directory, address=(LOOPBACK, 0)):
    """Stop accepting requests and drain the front before stopping its upstream."""
    _require_authority()

    @contextmanager
    def session_context():
        archive = Archive(records, directory)
        failed = threading.Event()
        with ExitStack() as stack:
            def start(bind, proxy=None):
                server = stack.enter_context(SerialServer(bind, archive, failed, proxy))
                worker = threading.Thread(target=server.serve_forever, args=(0.05,))
                worker.start()
                stack.callback(worker.join)
                stack.callback(server.shutdown)
                return server.server_address

            private = start((LOOPBACK, 0))
            public = start(address, Proxy(private, archive.receipts))
            yield public
        if failed.is_set():
            raise RuntimeError("Archive transport or persistence failure")

    return session_context()


def _wait_for_seal(listener, stopping):
    _require_authority()
    listener.settimeout(0.1)
    while not stopping.is_set():
        try:
            client, _ = listener.accept()
        except socket.timeout:
            continue
        try:
            client.settimeout(1)
            with client.makefile("rb") as stream:
                if stream.readline(6) == b"seal\n":
                    return client
            client.sendall(b"failed\n")
        except OSError:
            pass
        client.close()
    return None


def run_archive(records, directory, address, stopping, ready=None):
    _require_authority()
    path = directory / "seal.sock"
    directory.chmod(0o700)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        client = None
        outcome = b"failed\n"
        try:
            path.chmod(0o600)
            listener.listen(1)
            try:
                with serve(records, directory, address) as public:
                    if ready is not None:
                        ready(public)
                    client = _wait_for_seal(listener, stopping)
                outcome = b"sealed\n"
            except RuntimeError:
                if client is None:
                    raise
        finally:
            listener.close()
            path.unlink()
            if client is not None:
                with client:
                    try:
                        client.sendall(outcome)
                    except OSError as exc:
                        _append(directory / "errors.jsonl",
                                dict(side="seal", error=type(exc).__name__))
    stopping.wait()


def main(directory=Path("/run/archive"), address=("0.0.0.0", 8080), ready=None):
    _require_authority()
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    records = json.loads(Path("records.json").read_bytes())
    run_archive(records, directory, address, stopping, ready)


if __name__ == "__main__":
    main()
