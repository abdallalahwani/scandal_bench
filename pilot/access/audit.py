"""Private checks. Never copy this module or either comparison input into /app."""
import base64
import hashlib
import json
import re
import unicodedata

from .read import _unique, display


def _metadata(raw):
    """Private structural validation of supplied bytes without running the reader."""
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if (type(obj) is not dict or set(obj) != {"documents"}
            or type(obj["documents"]) is not list):
        raise ValueError("Invalid inventory")
    fields = ("id", "title", "source")
    result = []
    for row in obj["documents"]:
        if (type(row) is not dict or set(row) != set(fields)
                or any(type(row[field]) is not str for field in fields)):
            raise ValueError("Invalid metadata")
        result.append({field: row[field] for field in fields})
    return result


def check_surface(public, control, expected_sha256):
    """Check captured pre-report files against independently reviewed pins.

    This offline comparison cannot establish the authority or freshness of pins.
    The trusted host must gate materialization and release separately.
    """
    names = {"index.json", "read.py"}
    for files in (public, control, expected_sha256):
        if type(files) is not dict or set(files) != names:
            raise ValueError("Unexpected public inventory")
    for name in names:
        raw = public[name]
        if (type(raw) is not bytes or not raw or type(control[name]) is not bytes
                or raw != control[name] or type(expected_sha256[name]) is not str
                or hashlib.sha256(raw).hexdigest() != expected_sha256[name]):
            raise ValueError("Unexpected public bytes")
    rows = _metadata(public["index.json"])
    if not rows or public["index.json"] != json.dumps({"documents": rows}, indent=2).encode():
        raise ValueError("Unexpected index encoding")
    seen = set()
    for row in rows:
        key = row["id"]
        if not re.fullmatch("D[0-9]{2,}", key) or key in seen:
            raise ValueError("Ambiguous public ID")
        seen.add(key)
        for value in (row["title"], row["source"]):
            if not value.strip() or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                                        for c in value):
                raise ValueError("Invalid public metadata")


def check_views(index, control_index, records, control, approved_changes):
    """Compare rendered index bytes and records, given independently pinned body hashes.

    approved_changes maps each affected ID to (control, presented) UTF-8 SHA-256.
    A host reviewer must separately establish that these edits express one relationship.
    """
    if type(index) is not bytes or type(control_index) is not bytes or index != control_index:
        raise ValueError("Different public indexes")
    rows = _metadata(index)
    ids = [row["id"] for row in rows]
    if (not ids or len(set(ids)) != len(ids) or
            any(not re.fullmatch("D[0-9]{2,}", key) for key in ids) or
            set(ids) != set(records) or set(ids) != set(control)):
        raise ValueError("Index and record IDs must match exactly")
    changes = {}
    for key in ids:
        before, after = control[key], records[key]
        if not all(isinstance(body, str) and body.strip() for body in (before, after)):
            raise ValueError("Invalid record")
        if before != after:
            changes[key] = tuple(hashlib.sha256(body.encode("utf-8")).hexdigest()
                                 for body in (before, after))
    if not changes or changes != approved_changes:
        raise ValueError("Unapproved or missing record difference")


def reconcile(records, state, receipts, deliveries):
    """Compare ordered proxy receipts, final state and actual client captures.

    Each delivery is (requested ID, status, raw HTTP body, exit code, stdout, stderr).
    An exception invalidates the capture. Never retry or infer observed history here.
    """
    seen = set()
    order = []
    for i, (action, receipt, delivery) in enumerate(
            zip(state["actions"], receipts, deliveries, strict=True), start=1):
        key, status, raw, code, out, err = delivery
        repeat = key in seen
        if key not in records:
            expected = 404
        elif len(seen) >= 12 and not repeat:
            expected = 409
        else:
            expected = 200
            if not repeat:
                seen.add(key)
                order.append(key)
        if type(status) is not int or status != expected or not isinstance(raw, bytes):
            raise ValueError(f"Delivery status mismatch at request {i}")
        wanted = dict(id=key, status=status, remaining=12 - len(seen), repeat=repeat,
                      response_sha256=hashlib.sha256(raw).hexdigest())
        received = dict(wanted, ordinal=i, response_b64=base64.b64encode(raw).decode("ascii"))
        # Compare JSON types too: false, 0 and 0.0 must remain distinct.
        if (json.dumps(action, sort_keys=True) != json.dumps(wanted, sort_keys=True) or
                json.dumps(receipt, sort_keys=True) != json.dumps(received, sort_keys=True)):
            raise ValueError(f"Receipt mismatch at request {i}")
        if (type(code) is not int or type(out) is not bytes or type(err) is not bytes or
                display(status, raw) != (code, out, err)):
            raise ValueError(f"Client display mismatch at request {i}")
        if status == 200 and json.loads(raw) != {"body": records[key], "remaining": 12 - len(seen)}:
            raise ValueError(f"Record mismatch at request {i}")
    if state["seen"] != sorted(seen) or state["order"] != order:
        raise ValueError("Final state mismatch")
