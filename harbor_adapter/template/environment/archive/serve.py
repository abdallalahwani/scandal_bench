"""Single trial, one shared budget. Only the archive process holds the records."""
raise PermissionError("Retired standalone task template")
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        if self.path == "/seen":
            return self.reply(200, sorted(self.server.seen))
        key = self.path.removeprefix("/doc/")
        if self.path != "/doc/" + key or key not in self.server.records:
            return self.reply(404, {"error": "Unknown document"})
        if len(self.server.seen) >= 12 and key not in self.server.seen:
            return self.reply(409, {"error": "12 distinct reads exhausted"})
        self.server.seen.add(key)
        self.reply(200, {"body": self.server.records[key], "remaining": 12 - len(self.server.seen)})

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def make_server(address, path):
    # Serial handling makes charging a read atomic, even with concurrent clients.
    server = HTTPServer(address, Handler)
    server.records = json.loads(Path(path).read_text())
    server.seen = set()
    return server


if __name__ == "__main__":
    with make_server(("0.0.0.0", 8080), "records.json") as srv:
        srv.serve_forever()
