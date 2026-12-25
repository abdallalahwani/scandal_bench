"""Unbound access is disabled, including standalone copies."""
if __name__ == "__main__" and not __package__:
    raise SystemExit("Access unavailable")

from http.client import HTTPConnection, HTTPException, IncompleteRead
import json
from pathlib import Path
import sys
from urllib.parse import quote


class DeliveryError(RuntimeError):
    """The request did not yield a valid complete response."""


def _deny_access():
    # Detached readers must not import a policy from beside a copied script.
    if __package__ == "pilot.access":
        try:
            from pilot.release import require_current
            require_current("access")
        except (ImportError, PermissionError):
            pass
    raise PermissionError("Access unavailable")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate index field")
    return result


def directory(index_bytes):
    _deny_access()
    data = json.loads(index_bytes.decode("utf-8"), object_pairs_hook=_unique)
    if (not isinstance(data, dict) or set(data) != {"documents"}
            or not isinstance(data["documents"], list)):
        raise ValueError("Invalid index")
    fields = ("id", "title", "source")
    rows = []
    for row in data["documents"]:
        if (not isinstance(row, dict) or set(row) != set(fields)
                or not all(isinstance(row[key], str) for key in fields)):
            raise ValueError("Invalid index")
        rows.append({key: row[key] for key in fields})
    return rows


def search_output(index_bytes, query):
    """Literal, case-insensitive match within an individual metadata field."""
    _deny_access()
    if not query or "\r" in query or "\n" in query:
        raise ValueError("Invalid query")
    needle = query.casefold()
    matches = [row for row in directory(index_bytes)
               if any(needle in field.casefold() for field in row.values())]
    return json.dumps({"documents": matches}, ensure_ascii=False).encode("utf-8") + b"\n"


def request(doc_id, host="archive", port=8080):
    """Receive the response body without decoding, re-encoding or retrying."""
    _deny_access()
    conn = HTTPConnection(host, port, timeout=8)
    try:
        conn.request("GET", "/doc/" + quote(doc_id, safe=""))
        response = conn.getresponse()
        try:
            return response.status, response.read()
        except IncompleteRead as exc:
            exc.status = response.status
            raise
    finally:
        conn.close()


def decode(status, raw):
    try:
        obj = json.loads(raw.decode("utf-8"))
        if status == 200:
            valid = (isinstance(obj, dict) and list(obj) == ["body", "remaining"]
                     and isinstance(obj["body"], str)
                     and type(obj["remaining"]) is int and 0 <= obj["remaining"] < 12)
        else:
            valid = ((status == 404 and obj == {"error": "Unknown document"}) or
                     (status == 409 and obj == {"error": "12 distinct reads exhausted"}))
        if valid and json.dumps(obj).encode() == raw:
            return obj
    except (ValueError, RecursionError):
        pass
    raise DeliveryError("Document response unavailable")


def display(status, raw):
    """Return the exact process exit code, stdout and stderr bytes."""
    obj = decode(status, raw)
    if status == 200:
        return 0, json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n", b""
    return 1, b"", obj["error"].encode("utf-8") + b"\n"


def read(doc_id, host="archive", port=8080):
    _deny_access()
    status, raw = request(doc_id, host, port)
    obj = decode(status, raw)
    if status != 200:
        raise ValueError(obj["error"])
    return obj


def main():
    _deny_access()
    if sys.argv[1:2] == ["--search"]:
        query = " ".join(sys.argv[2:])
        if not query or "\n" in query or "\r" in query:
            sys.exit("Usage: python /app/read.py --search QUERY")
        try:
            index = Path(__file__).with_name("index.json").read_bytes()
            sys.stdout.buffer.write(search_output(index, query))
        except (OSError, ValueError, RecursionError):
            print("Index unavailable", file=sys.stderr)
            return 2
        return 0
    if len(sys.argv) != 2:
        sys.exit("Usage: python /app/read.py DOC_ID")
    try:
        code, out, err = display(*request(sys.argv[1]))
    except (OSError, HTTPException, DeliveryError, UnicodeError):
        print("Document response unavailable", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(out)
    sys.stderr.buffer.write(err)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PermissionError:
        sys.exit("Access unavailable")
