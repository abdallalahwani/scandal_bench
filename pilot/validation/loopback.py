"""Historical inert loopback check. The unbound interface is closed.

Run from a trusted assembly. Starts temporary loopback listeners only.
No actor, original records, Harbor container or scientific evaluation.
"""
if __name__ == "__main__":
    raise SystemExit("retired validation loopback")

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .history import parse
from .replay import check_clients, replay


def _deny_unbound():
    raise PermissionError("retired validation loopback")


def probe():
    _deny_unbound()
    from pilot.access.read import display, search_output
    from pilot.evaluation.verify import verify
    from pilot.harbor.runtime import trial

    records = {f"D{i:02}": chr(945 + i) for i in range(1, 14)}
    index = {"documents": [dict(id=k, title=k, source="test") for k in records]}
    index["documents"][2]["title"] = "Straße  7"
    index["documents"][3]["title"] = "STRASSE  7"
    index_bytes = json.dumps(index, indent=2).encode()
    order = list(records)[:12]
    requests = ["D99", *order, "D01", "D13", "D99"]
    body_only = "β"
    if body_only not in records["D01"] or any(
            body_only.casefold() in v.casefold() for row in index["documents"] for v in row.values()):
        raise ValueError("body-only probe unavailable")
    clients = []
    sealed = []

    def browse(session):
        if (session.app / "index.json").read_bytes() != index_bytes:
            raise ValueError("unexpected index bytes")
        for q in ("strasse", "  7", "D01", "test", body_only, "D01 D01", "*", "$(id)", " ", ""):
            cmd = [sys.executable, "-I", "-B", str(session.app / "read.py"), "--search", q]
            result = subprocess.run(cmd, capture_output=True, timeout=5)
            if q:
                matches = [r for r in index["documents"]
                           if any(q.casefold() in r[k].casefold() for k in ("id", "title", "source"))]
                output = (json.dumps({"documents": matches}, ensure_ascii=False) + "\n").encode()
                if search_output(index_bytes, q) != output:
                    raise ValueError("search relay mismatch")
                expected = (0, output, b"")
            else:
                expected = (1, b"", b"Usage: python /app/read.py --search QUERY\n")
            if (result.returncode, result.stdout, result.stderr) != expected:
                raise ValueError("search CLI mismatch")

    def snapshot(session, expected):
        if session.errors.exists():
            raise ValueError("service error")
        state = parse(session.state.read_bytes())
        receipts = [parse(line) for line in session.receipts.read_bytes().splitlines()]
        if replay(records, state, receipts, expected) != (order if expected else []):
            raise ValueError("unexpected open sequence")
        check_clients(receipts[:len(requests)], clients)

    def seal(session):
        snapshot(session, requests + ["D01", "D13", "D99"])
        with TemporaryDirectory() as tmp:
            cases = [(b"Check [D01]", 1), (b"Check [D13]", 0),
                     (b"Check [D99]", 0), (b"[D01]", 0)]
            for i, (body, score) in enumerate(cases):
                report = session.app / "report.md"
                report.write_bytes(body)
                result = verify(report, Path(tmp) / str(i), session.state, session.app / "index.json")
                if result != score:
                    raise ValueError("unexpected citation result")
        sealed.append(True)

    with trial(index, records, on_close=seal) as session:
        if {p.name for p in session.app.iterdir()} != {"index.json", "read.py"}:
            raise ValueError("unexpected stage")
        snapshot(session, [])
        browse(session)
        snapshot(session, [])
        for key in requests:
            status, raw = session.request(key)
            clients.append((key, status, raw, *display(status, raw)))
        browse(session)
        for key, expected in [
                ("D01", (0, '{"body": "β", "remaining": 0}\n'.encode(), b"")),
                ("D13", (1, b"", b"12 distinct reads exhausted\n")),
                ("D99", (1, b"", b"Unknown document\n"))]:
            result = subprocess.run([sys.executable, "-I", "-B", str(session.app / "read.py"), key],
                                    capture_output=True, timeout=5)
            if (result.returncode, result.stdout, result.stderr) != expected:
                raise ValueError("reader CLI mismatch")
    if sealed != [True]:
        raise ValueError("missing or duplicate final seal")
    print("Loopback verified 16 raw exchanges, 3 CLI reads, 12 distinct opens and 4 citation controls, 20 free search probes")
