import base64
import concurrent.futures
import hashlib
import http.client
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from pilot.harbor import service
from pilot.harbor.runtime import trial


READER = '''import http.client
import json
import sys
from urllib.parse import quote

def request(doc_id, host="archive", port=8080):
    connection = http.client.HTTPConnection(host, port, timeout=4)
    try:
        connection.request("GET", "/doc/" + quote(doc_id, safe=""))
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()

def read(doc_id, host="archive", port=8080):
    status, raw = request(doc_id, host, port)
    result = json.loads(raw)
    if status != 200:
        raise ValueError(result["error"])
    return result

if __name__ == "__main__":
    try:
        print(json.dumps(read(sys.argv[1])))
    except ValueError as error:
        sys.exit(str(error))
'''


def lines(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def request(address, path, method="GET"):
    conn = http.client.HTTPConnection(*address, timeout=4)
    try:
        conn.request(method, path)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        # Only the inert fixture may exercise the preserved legacy implementation.
        for module in ("runtime", "service"):
            guard = patch(f"pilot.harbor.{module}._require_authority", return_value=None)
            guard.start()
            self.addCleanup(guard.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.reader = self.directory / "read.py"
        self.reader.write_text(READER)
        self.records = {f"D{i:02}": f"X{i}" for i in range(1, 14)}
        self.records["D01"] = "Φ\n\t"
        self.index = {"documents": [
            {"id": key, "title": "T", "source": "S"} for key in self.records
        ]}

    def session(self, seal=None):
        return trial(self.index, self.records, reader=self.reader, on_close=seal)

    def test_budget_and_reconciliation(self):
        expected = []
        with self.session() as t:
            for key in ["D02", "D02", "X", "D01", *list(self.records)[2:],
                        "D01", "D13", "X"]:
                order = list(dict.fromkeys(row["id"] for row in expected if row["status"] == 200))
                repeat = key in order
                if key == "X" or key == "D13":
                    code, error = ((404, "Unknown document") if key == "X" else
                                   (409, "12 distinct reads exhausted"))
                    with self.assertRaisesRegex(ValueError, error):
                        t.read(key)
                    body = {"error": error}
                else:
                    code = 200
                    if not repeat:
                        order.append(key)
                    body = {"body": self.records[key], "remaining": 12 - len(order)}
                    self.assertEqual(t.read(key), body)
                raw = json.dumps(body).encode()
                action = dict(id=key, status=code, remaining=12 - len(order), repeat=repeat,
                              response_sha256=hashlib.sha256(raw).hexdigest())
                expected.append(action)
                self.assertEqual(lines(t.receipts)[-1], dict(
                    action, ordinal=len(expected), response_b64=base64.b64encode(raw).decode()))
            self.assertEqual(json.loads(t.state.read_bytes()),
                             dict(actions=expected, seen=sorted(order), order=order))
            self.assertEqual(len(lines(t.receipts)), len(expected))

    def test_public_stage_and_fresh_state(self):
        self.records["a /?%"] = "Z"
        self.index["documents"].append(dict(id="a /?%", title="T", source="S"))
        for _ in range(2):
            with self.session() as t:
                self.assertEqual(t.app.parent, Path("/tmp"))
                self.assertEqual({p.name for p in t.app.iterdir()}, {"read.py", "index.json"})
                self.assertEqual((t.app / "index.json").read_bytes(),
                                 json.dumps(self.index, indent=2).encode())
                self.assertEqual(t.state.stat().st_mode & 0o777, 0o600)
                self.assertFalse(t.errors.exists())
                self.assertEqual((t.app / "read.py").read_text().count('host="127.0.0.1"'), 2)
                self.assertEqual(json.loads(t.state.read_bytes()), dict(seen=[], order=[], actions=[]))
                self.assertEqual(t.receipts.read_bytes(), b"")
                self.assertNotIn(str(Path.cwd()), (t.app / "read.py").read_text())
                cmd = [sys.executable, "-I", "-B", "read.py"]
                run = subprocess.run(cmd + ["a /?%"], cwd=t.app, capture_output=True, check=True)
                self.assertEqual(json.loads(run.stdout), dict(body="Z", remaining=11))
                run = subprocess.run(cmd + ["X"], cwd=t.app, capture_output=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(run.stderr, b"Unknown document\n")
            self.assertFalse(t.app.exists())
            self.assertFalse(t.state.exists())

    def test_no_admin_or_reuse(self):
        with service.serve(self.records, self.directory) as address:
            self.assertEqual(request(address, "/health")[0], 200)
            for path in ["/state.json", "/records.json", "/receipts.jsonl", "/admin",
                         "/doc/D01?x", "/doc/../state.json"]:
                self.assertEqual(request(address, path)[0], 404)
            self.assertGreaterEqual(request(address, "/doc/D01", "POST")[0], 400)
            self.assertEqual((self.directory / "receipts.jsonl").read_bytes(), b"")
            request(address, "/doc/D01")
        for name in ["state.json", "receipts.jsonl", "state.tmp", "errors.jsonl"]:
            directory = self.directory / ("old-" + name)
            directory.mkdir()
            file = directory / name
            file.write_bytes(b"X")
            with self.assertRaises(FileExistsError):
                with service.serve(self.records, directory):
                    self.fail()
            self.assertEqual(file.read_bytes(), b"X")

    def test_concurrent(self):
        with self.session() as t:
            def open_one(key):
                try:
                    return t.read(key)
                except ValueError as exc:
                    return str(exc)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(open_one, list(self.records) * 2))
            self.assertEqual(results.count("12 distinct reads exhausted"), 2)
            state = json.loads(t.state.read_bytes())
            self.assertEqual(len(state["seen"]), 12)
            receipts = lines(t.receipts)
            self.assertEqual(len(receipts), 26)
            self.assertEqual(sum(row["repeat"] for row in receipts), 12)
            for i, row in enumerate(receipts, 1):
                self.assertEqual(row.pop("ordinal"), i)
                row.pop("response_b64")
                self.assertEqual(row, state["actions"][i - 1])

    def test_last_slot_duplicate_race(self):
        with self.session() as t:
            for key in list(self.records)[:11]:
                t.read(key)
            barrier = threading.Barrier(4)
            def compete(key):
                barrier.wait(timeout=3)
                return key, t.request(key)

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(compete, ["D12", "D13"] * 2))
            state = json.loads(t.state.read_bytes())
            self.assertEqual(t.state.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(state["order"]), 12)
            winner = state["order"][-1]
            self.assertIn(winner, ("D12", "D13"))
            for key, result in results:
                if key == winner:
                    expected = (200, json.dumps(dict(body=self.records[key], remaining=0)).encode())
                else:
                    expected = (409, b'{"error": "12 distinct reads exhausted"}')
                self.assertEqual(result, expected)
            self.assertEqual(t.request("X"), (404, b'{"error": "Unknown document"}'))
            rows = lines(t.receipts)[11:15]
            self.assertEqual([row["repeat"] for row in rows if row["id"] == winner],
                             [False, True])
            self.assertTrue(all(row["remaining"] == 0 for row in rows))

    def test_actual_upstream_bytes(self):
        raw = b'{  "body":"X", "remaining":11 }'
        with patch.object(service.Archive, "open", return_value=(200, raw)):
            with service.serve(self.records, self.directory) as address:
                self.assertEqual(request(address, "/doc/D01"), (200, raw))
        receipt, = lines(self.directory / "receipts.jsonl")
        self.assertEqual(base64.b64decode(receipt["response_b64"]), raw)
        self.assertEqual(receipt["response_sha256"], hashlib.sha256(raw).hexdigest())

    def test_interrupted_forward(self):
        captured = []
        def seal(t):
            captured.extend(lines(t.receipts))
            captured.extend(lines(t.errors))

        original = service.Handler.reply
        def disconnect(handler, status, raw):
            if handler.server.proxy:
                raise BrokenPipeError()
            return original(handler, status, raw)

        with patch.object(service.Handler, "reply", disconnect):
            with self.assertRaisesRegex(RuntimeError, "transport"):
                with self.session(seal) as t:
                    with self.assertRaises(http.client.RemoteDisconnected):
                        t.read("D01")
        self.assertEqual(captured[0]["ordinal"], 1)
        self.assertEqual(captured[1], dict(id="D01", side="proxy", error="BrokenPipeError"))

    def test_write_timeout_marks_service_unhealthy(self):
        original = service.Handler.reply

        def timeout(handler, status, raw):
            if handler.server.proxy and handler.path == "/doc/D01":
                raise socket.timeout()
            return original(handler, status, raw)

        with patch.object(service.Handler, "reply", timeout):
            with self.assertRaisesRegex(RuntimeError, "transport"):
                with service.serve(self.records, self.directory) as address:
                    with self.assertRaises(http.client.RemoteDisconnected):
                        request(address, "/doc/D01")
                    self.assertEqual(request(address, "/health")[0], 503)
                    self.assertEqual(request(address, "/doc/D02")[0], 503)
        self.assertEqual(len(lines(self.directory / "receipts.jsonl")), 1)
        self.assertEqual(lines(self.directory / "errors.jsonl")[0]["id"], "D01")

    def test_drain_before_seal(self):
        entered = threading.Event()
        release = threading.Event()
        addresses = []
        sealed = []
        original = service.Handler.do_GET

        def pause(handler):
            if handler.server.proxy is None:
                return original(handler)
            addresses.extend([handler.server.server_address, handler.server.proxy.upstream])
            entered.set()
            if not release.wait(4):
                raise TimeoutError()
            return original(handler)

        def seal(t):
            self.assertEqual(len(addresses), 2)
            for address in addresses:
                with self.assertRaises(OSError):
                    socket.create_connection(address, timeout=1).close()
            sealed.append(lines(t.receipts))

        with concurrent.futures.ThreadPoolExecutor() as pool:
            with patch.object(service.Handler, "do_GET", pause):
                with self.session(seal) as t:
                    future = pool.submit(t.read, "D01")
                    self.assertTrue(entered.wait(3))
                    timer = threading.Timer(0.2, release.set)
                    timer.start()
                timer.join()
            self.assertEqual(future.result()["remaining"], 11)
        self.assertEqual(sealed[0][0]["id"], "D01")

    def test_private_seal_and_sigterm(self):
        script = """
import json
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import service
from unittest.mock import patch
fetch = service.Proxy.fetch
def delayed(proxy, path, key):
    print("active", flush=True)
    if not sys.stdin.readline():
        raise RuntimeError()
    return fetch(proxy, path, key)
service.Proxy.fetch = delayed
with patch.object(service, "_require_authority", return_value=None):
    service.main(Path.cwd(), ("127.0.0.1", 0),
                 lambda address: print(json.dumps(address), flush=True))
"""
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            directory = Path(temp)
            (directory / "records.json").write_bytes(json.dumps(self.records).encode())
            path = directory / "seal.sock"
            with subprocess.Popen([sys.executable, "-I", "-B", "-c", script,
                                   str(Path(service.__file__).parent)], cwd=temp,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    address = tuple(json.loads(proc.stdout.readline()))
                    self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(request(address, "/seal")[0], 404)
                    with socket.socket(socket.AF_UNIX) as invalid:
                        invalid.settimeout(2)
                        invalid.connect(str(path))
                        invalid.sendall(b"bad\n")
                        self.assertEqual(invalid.recv(32), b"failed\n")
                    with concurrent.futures.ThreadPoolExecutor() as pool:
                        last = pool.submit(request, address, "/doc/D01")
                        self.assertEqual(proc.stdout.readline(), b"active\n")
                        with socket.socket(socket.AF_UNIX) as client:
                            client.connect(str(path))
                            client.sendall(b"seal\n")
                            client.settimeout(0.2)
                            with self.assertRaises(socket.timeout):
                                client.recv(32)
                            proc.stdin.write(b"go\n")
                            proc.stdin.flush()
                            client.settimeout(3)
                            self.assertEqual(client.recv(32), b"sealed\n")
                        self.assertEqual(last.result()[0], 200)
                    self.assertFalse(path.exists())
                    self.assertIsNone(proc.poll())
                    with self.assertRaises(OSError):
                        request(address, "/doc/D02")
                    self.assertEqual([r["id"] for r in lines(directory / "receipts.jsonl")],
                                     ["D01"])
                    proc.terminate()
                    self.assertEqual(proc.wait(timeout=3), 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_seal_reports_transport_failure(self):
        stopping = threading.Event()
        ready = concurrent.futures.Future()
        original = service.Handler.reply

        def disconnect(handler, status, raw):
            if handler.server.proxy:
                raise BrokenPipeError()
            return original(handler, status, raw)

        with tempfile.TemporaryDirectory(dir="/tmp") as temp, patch.object(
                service.Handler, "reply", disconnect), concurrent.futures.ThreadPoolExecutor() as pool:
            worker = pool.submit(service.run_archive, self.records, Path(temp),
                                 ("127.0.0.1", 0), stopping, ready.set_result)
            try:
                address = ready.result(timeout=3)
                with self.assertRaises(http.client.RemoteDisconnected):
                    request(address, "/doc/D01")
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(3)
                    client.connect(str(Path(temp) / "seal.sock"))
                    client.sendall(b"seal\n")
                    self.assertEqual(client.recv(32), b"failed\n")
                self.assertFalse(worker.done())
                with self.assertRaises(OSError):
                    request(address, "/health")
            finally:
                stopping.set()
            worker.result(timeout=3)
