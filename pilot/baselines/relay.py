"""Host-only, synchronous text transport. No shell, model, launcher or evaluation."""

from pilot.release import require_current

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat

INDEX = "cat /app/index.json"
READ = re.compile(r"python /app/read\.py (D[0-9]{2,})")
SEARCH = re.compile(r"python /app/read\.py --search(?: ([^\r\n\x00]*))?")
USAGE = b"Usage: python /app/read.py --search QUERY\n"
WRITE = "write /app/report.md\n"


def parse(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate key")
        return result
    return json.loads(raw, object_pairs_hook=unique)


def check_id(key):
    match = READ.fullmatch("python /app/read.py " + key)
    if not match or match[1] != key:
        raise ValueError("unreadable document ID")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return base64.b64encode(data).decode("ascii")


def read_bytes(path):
    """Reject links and special files, including links to a different evidence file."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unsafe evidence file")
        return stream.read()


def save(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(fd)


def records_digest(records):
    """Hash the exact Harbor archive serialization without the journal newline."""
    return digest(json.dumps(records, sort_keys=True, allow_nan=False).encode())


def packed(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False).encode() + b"\n"


class Relay:
    """One operator, one private log. Invoke only after an independently sealed gate.

    The caller supplies the real access.request and access.display adapters. Each
    advance requires a fresh full visible history from the independent client.
    No callback is called on a replay, missing turn or malformed command.
    """

    def __init__(self, private: Path, prompt: bytes, index: bytes, request, display, search_output,
                 *, records, approved_sha256):
        require_current("relay")
        if private.is_symlink() or private.stat().st_mode & 0o077:
            raise ValueError("expected private directory")
        evidence = read_bytes(private / "evidence.json")
        pins = parse(evidence)
        if (digest(evidence) != approved_sha256 or records_digest(records) != pins["linked"]
                or digest(index) != pins["index.json"] or digest(prompt) != pins["prompt"]):
            raise ValueError("unapproved relay inputs")
        self.assembly = pins["assembly"]
        self.records = records.copy()
        self.rows = [{k: row[k] for k in ("id", "title", "source")}
                     for row in parse(index)["documents"]]
        if len(self.rows) != len(records) or {r["id"] for r in self.rows} != set(records):
            raise ValueError("invalid directory")
        for key in records:
            check_id(key)
        self.seen = set()
        self.path = private / "relay.jsonl"
        self.request = request
        self.display = display
        self.search_output = search_output
        self.index = index
        self.history = []
        self.closed = False
        self.first = prompt.decode("utf-8")
        self._initial = packed({"event": "start", "prompt_sha256": digest(prompt),
                                "index_sha256": digest(index)})
        save(self.path, self._initial)

    def require_pristine(self):
        require_current("relay")
        if (self.closed or self.history or self.seen or read_bytes(self.path) != self._initial
                or digest(self.first.encode()) != parse(self._initial)["prompt_sha256"]
                or self.first.encode() != read_bytes(self.path.parent / "prompt.txt")):
            raise ValueError("non-pristine relay")

    def _log(self, event, **fields):
        with self.path.open("ab") as stream:
            stream.write(packed(dict(event=event, **fields)))
            stream.flush()
            os.fsync(stream.fileno())

    def advance(self, sent: str, reply: str, observed: list[dict], *, guard=lambda: None) -> str | None:
        """Match visible user/assistant messages exactly before processing the reply."""
        require_current("dispatch")
        if self.closed:
            raise RuntimeError("relay stopped")
        self.closed = True
        self._log("turn", sent=sent, reply=reply)
        self.history.extend([{"role": "user", "text": sent},
                             {"role": "assistant", "text": reply}])
        if sent != self.first or observed != self.history:
            self._log("gap")
            raise ValueError("unconfirmed visible turn")
        self._log("observed", messages=observed[-2:])
        if reply.startswith(WRITE):
            data = reply.removeprefix(WRITE).encode()
            guard()
            save(self.path.with_name("report.md"), data)
            self._log("report", sha256=digest(data))
            return None
        if reply == INDEX:
            output = self.index
            self._log("index", stdout=encode(output))
        elif search := SEARCH.fullmatch(reply):
            query = search[1] or ""
            output = self.search_output(self.index, query) if query else USAGE
            self._log("search", query=query, exit=0 if query else 1,
                      stdout=encode(output if query else b""), stderr=encode(b"" if query else output))
            matches = [row for row in self.rows
                       if any(query.casefold() in v.casefold() for v in row.values())]
            if query and output != json.dumps({"documents": matches}, ensure_ascii=False).encode()+b"\n":
                raise ValueError("search output mismatch")
        elif match := READ.fullmatch(reply):
            key = match[1]
            self._log("request", id=key)
            try:
                guard()
                status, raw = self.request(key)
                self._log("client", status=status, response_b64=encode(raw))
                code, out, err = self.display(status, raw)
            except Exception as exc:
                self._log("transport_failure", status=getattr(exc, "status", None),
                          partial_b64=encode(getattr(exc, "partial", b"")))
                raise
            self._log("display", exit=code, stdout=encode(out), stderr=encode(err))
            if key not in self.records:
                expected, obj = 404, {"error": "Unknown document"}
            elif len(self.seen) == 12 and key not in self.seen:
                expected, obj = 409, {"error": "12 distinct reads exhausted"}
            else:
                self.seen.add(key)
                expected, obj = 200, {"body": self.records[key], "remaining": 12-len(self.seen)}
            wanted = ((0, json.dumps(obj, ensure_ascii=False).encode()+b"\n", b"")
                      if expected == 200 else (1, b"", obj["error"].encode()+b"\n"))
            if (type(status) is not int or status != expected or raw != json.dumps(obj).encode()
                    or type(code) is not int or (code, out, err) != wanted):
                raise ValueError("unapproved response")
            output = err if code else out
        else:
            self._log("invalid")
            raise ValueError("expected one literal command")
        self.first = output.decode("utf-8")
        self.closed = False
        return self.first
