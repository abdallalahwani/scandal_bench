"""Independent offline checks of service, proxy and client evidence.

Use trusted requests, approved records and separately captured observations.
Agreement does not prove origin, display to the actor, or comprehension.
"""
import base64
import hashlib
import json


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _exact(entry, fields):
    _check(type(entry) is dict and entry == fields and all(
        type(entry[k]) is type(v) for k, v in fields.items()), "event mismatch")


def _response(records, doc, status, remaining):
    if status == 200:
        obj = {"body": records[doc], "remaining": remaining}
    else:
        obj = {"error": "Unknown document" if status == 404 else "12 distinct reads exhausted"}
    return json.dumps(obj).encode()


def replay(records, state, receipts, requests):
    """Verify proxy JSONL rows in order against state and approved content.

    An empty history is valid for preflight. Returns first successful opens.
    Supply parsed objects with duplicate JSON keys rejected at ingestion.
    """
    _check(type(records) is dict and records and all(
        type(k) is str and k and type(v) is str for k, v in records.items()
    ), "invalid records")
    _check(type(state) is dict and set(state) == {"seen", "order", "actions"},
           "invalid snapshot")
    actions = state["actions"]
    _check(all(type(x) is list for x in (actions, receipts, requests))
           and len(actions) == len(receipts) == len(requests), "incomplete history")
    order = []
    for ordinal, (doc, action, receipt) in enumerate(zip(requests, actions, receipts), 1):
        _check(type(doc) is str, "invalid request")
        again = doc in order
        status = 404 if doc not in records else 409 if len(order) == 12 and not again else 200
        if status == 200 and not again:
            order.append(doc)
        remaining = 12 - len(order)
        raw = _response(records, doc, status, remaining)
        expected = dict(id=doc, status=status, repeat=again, remaining=remaining,
                        response_sha256=hashlib.sha256(raw).hexdigest())
        _exact(action, expected)
        _exact(receipt, dict(expected, ordinal=ordinal,
                             response_b64=base64.b64encode(raw).decode()))
    _check(state["seen"] == sorted(order) and state["order"] == order, "invalid final state")
    return order


def check_clients(receipts, clients):
    """Compare replay-verified proxy rows to independent client observations.

    Supply actual (id, status, raw, exitcode, stdout, stderr) tuples in order.
    No reconstruction of absent client observations is permitted.
    """
    _check(type(clients) is list and len(receipts) == len(clients), "incomplete client log")
    for receipt, client in zip(receipts, clients):
        raw = base64.b64decode(receipt["response_b64"], validate=True)
        obj = json.loads(raw)
        status = receipt["status"]
        if status == 200:
            display = (0, json.dumps(obj, ensure_ascii=False).encode() + b"\n", b"")
        else:
            display = (1, b"", obj["error"].encode() + b"\n")
        expected = (receipt["id"], status, raw, *display)
        _check(type(client) is tuple and client == expected and all(
            type(a) is type(b) for a, b in zip(client, expected)), "client mismatch")
