"""Offline protocol checks using inert strings, no case or investigation."""
import base64
import hashlib
import json
from io import BytesIO, TextIOWrapper
from unittest.mock import patch
import sys
import tempfile
import threading
import unittest
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from pilot.access import audit, read


def fixture_cli(*args):
    """Capture inert CLI formatting in-process, never execute a staged reader."""
    out = TextIOWrapper(BytesIO(), encoding="utf-8", write_through=True)
    err = TextIOWrapper(BytesIO(), encoding="utf-8", write_through=True)
    with patch.object(sys, "argv", ["read.py", *args]), patch.object(sys, "stdout", out), \
            patch.object(sys, "stderr", err):
        try:
            code = read.main()
        except SystemExit as exc:
            print(exc.code, file=err)
            code = 1
        return code, out.buffer.getvalue(), err.buffer.getvalue()


class Endpoint(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.paths.append(self.path)
        status, raw, missing = self.server.reply
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw) + missing))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class ReaderTests(unittest.TestCase):
    def test_client(self):
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Endpoint))
        server.paths = []
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / "read.py"
        original = Path(read.__file__).read_bytes()
        defaults = b'host="archive", port=8080'
        local = f'host="127.0.0.1", port={server.server_port}'.encode()
        script.write_bytes(original.replace(defaults, local))
        self.assertEqual(script.read_bytes().replace(local, defaults), original)

        self.enterContext(patch.object(read, "_deny_access"))
        connection = read.HTTPConnection

        def invoke(*args):
            with patch.object(read, "HTTPConnection",
                              side_effect=lambda *a, **kw: connection(*server.server_address, **kw)):
                return fixture_cli(*args)

        self.assertEqual(invoke(), (1, b"", b"Usage: python /app/read.py DOC_ID\n"))
        self.assertEqual(server.paths, [])
        raw = b'{"body": "\\u00e9", "remaining": 11}'
        server.reply = 200, raw, 0
        self.assertEqual(read.request("D01", *server.server_address), (200, raw))
        self.assertEqual(invoke("D01"), (0, '{"body": "é", "remaining": 11}\n'.encode(), b""))
        self.assertEqual(read.read("D01", *server.server_address), json.loads(raw))
        for status, message in [(404, "Unknown document"), (409, "12 distinct reads exhausted")]:
            server.reply = status, json.dumps({"error": message}).encode(), 0
            self.assertEqual(invoke("x /?#"), (1, b"", message.encode() + b"\n"))
            self.assertEqual(server.paths[-1], "/doc/x%20%2F%3F%23")
            with self.assertRaisesRegex(ValueError, message):
                read.read("D01", *server.server_address)
        for status, full in [(200, raw), (409, b'{"error": "12 distinct reads exhausted"}')]:
            server.reply = status, full[:-1], 1
            count = len(server.paths)
            with self.assertRaises(IncompleteRead) as incomplete:
                read.request("D01", *server.server_address)
            self.assertEqual(incomplete.exception.partial, full[:-1])
            self.assertEqual(incomplete.exception.status, status)
            self.assertEqual(len(server.paths), count + 1)
            self.assertEqual(invoke("D01"), (2, b"", b"Document response unavailable\n"))
            self.assertEqual(len(server.paths), count + 2)
        self.assertEqual(list(root.iterdir()), [script])

    def test_invalid_payloads(self):
        for raw in (b"", b"[]", b"{}", b"\xff", b'{"body": "x", "remaining": true}',
                    b'{"body": "x", "remaining": 12}', b'{"error": "private"}',
                    b'{"body": "x", "remaining": 1, "extra": 1}'):
            with self.assertRaises(read.DeliveryError):
                read.display(200, raw)
        with self.assertRaises(read.DeliveryError):
            read.display(500, b'{"error": "Unknown document"}')


class AuditTests(unittest.TestCase):
    def test_matched_views(self):
        rows = [{"id": k, "title": k, "source": "x"} for k in ("D02", "D01")]
        index = json.dumps({"documents": rows}).encode()
        a, b = {"D01": "A", "D02": "B"}, {"D01": "a", "D02": "B"}
        pins = {"D01": (hashlib.sha256(b"A").hexdigest(), hashlib.sha256(b"a").hexdigest())}
        audit.check_views(index, index, b, a, pins)
        changed = index.replace(b'"title": "D02"', b'"title": "X"')
        for field in (b'"title":', b'"id":', b'"documents":'):
            duplicate = index.replace(field, field + b'"hidden", ' + field)
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                audit.check_views(duplicate, duplicate, b, a, pins)
        for other, view in ((changed, b), (index + b" ", b), (index, a), (index, dict(b, D02="b")),
                            (index, dict(b, D03="x")), (index, dict(b, D01=""))):
            with self.assertRaises(ValueError):
                audit.check_views(index, other, view, a, pins)
        rows[0]["extra"] = "x"
        extra = json.dumps({"documents": rows}).encode()
        with self.assertRaises(ValueError):
            audit.check_views(extra, extra, b, a, pins)

    def test_ordered_client_receipts(self):
        ids = [f"D{i:02d}" for i in range(1, 14)]
        records = dict(zip(ids, ids))
        state = {"actions": [], "seen": ids[:12], "order": ids[:12]}
        receipts, deliveries = [], []
        for i, key in enumerate(["?", *ids, ids[0]], 1):
            remaining = max(0, 13 - i)
            if i == 1:
                status, result = 404, {"error": "Unknown document"}
            elif i == 14:
                status, result = 409, {"error": "12 distinct reads exhausted"}
            else:
                status, result = 200, {"body": key, "remaining": remaining}
            raw = json.dumps(result).encode()
            action = dict(id=key, status=status, remaining=remaining, repeat=i == 15,
                          response_sha256=hashlib.sha256(raw).hexdigest())
            state["actions"].append(action)
            receipts.append(dict(action, ordinal=i, response_b64=base64.b64encode(raw).decode()))
            deliveries.append((key, status, raw, *read.display(status, raw)))
        audit.reconcile(records, state, receipts, deliveries)
        for bad in (deliveries[:-1], deliveries[::-1],
                    [(*deliveries[0][:3], True, *deliveries[0][4:]), *deliveries[1:]],
                    [(*deliveries[0][:2], b"{}", *deliveries[0][3:]), *deliveries[1:]],
                    [(*deliveries[0][:-1], b""), *deliveries[1:]]):
            with self.assertRaises(ValueError):
                audit.reconcile(records, state, receipts, bad)
        for pos, bad_value in ((3, False), (3, 0.0), (4, bytearray(deliveries[1][4])),
                               (5, bytearray())):
            changed = list(deliveries[1])
            changed[pos] = bad_value
            with self.assertRaisesRegex(ValueError, "Client display mismatch"):
                audit.reconcile(records, state, receipts, [deliveries[0], changed, *deliveries[2:]])
        with self.assertRaisesRegex(ValueError, "Record mismatch"):
            audit.reconcile(dict(records, D01="x"), state, receipts, deliveries)
        receipts[0]["repeat"] = 0
        with self.assertRaises(ValueError):
            audit.reconcile(records, state, receipts, deliveries)
