"""Host-only replay starting with independently sealed visible message bytes."""
import hashlib
import json
import re

if __package__:
    from .replay import check_clients, replay
else:
    from replay import check_clients, replay


def parse(raw):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("duplicate key")
        return obj

    def reject(value):
        raise ValueError("invalid JSON number")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)


def _search(index, query):
    if not query:
        return b"Usage: python /app/read.py --search QUERY\n"
    matches = []
    for row in parse(index)["documents"]:
        fields = {k: row[k] for k in ("id", "title", "source")}
        if any(query.casefold() in v.casefold() for v in fields.values()):
            matches.append(fields)
    return (json.dumps({"documents": matches}, ensure_ascii=False) + "\n").encode()


def reconcile(*, prompt, index, history, history_sha256, report, records,
              state, receipts, clients):
    """Use approved prompt/index and independently retained client tuples.

    History must be pinned separately by the observer. Call after shutdown
    for a completed exchange only. Does not establish isolation or origin.
    """
    if hashlib.sha256(history).hexdigest() != history_sha256:
        raise ValueError("unsealed history")
    rows = parse(index)["documents"]
    if (type(rows) is not list or len(rows) != len(records)
            or {row["id"] for row in rows} != set(records)
            or any(set(row) != {"id", "title", "source"} for row in rows)):
        raise ValueError("unmatched index")
    turns = parse(history)
    if type(turns) is not list or not turns or len(turns) % 2:
        raise ValueError("incomplete exchange")
    expected = prompt
    requests = []
    for n in range(0, len(turns), 2):
        sent, reply = turns[n:n+2]
        if sent != {"role": "user", "text": expected.decode()}:
            raise ValueError("visible input differs")
        if (type(reply) is not dict or set(reply) != {"role", "text"}
                or reply["role"] != "assistant" or type(reply["text"]) is not str):
            raise ValueError("unexpected event")
        command = reply["text"]
        if command == "cat /app/index.json":
            expected = index
        elif match := re.fullmatch(r"python /app/read\.py --search(?: ([^\r\n\x00]*))?", command):
            expected = _search(index, match[1])
        elif match := re.fullmatch(r"python /app/read\.py (D[0-9]{2,})", command):
            if len(requests) >= len(clients):
                raise ValueError("missing client observation")
            _, _, _, code, out, err = clients[len(requests)]
            requests.append(match[1])
            expected = err if code else out
        elif command.startswith("write /app/report.md\n"):
            if n + 2 != len(turns) or command.partition("\n")[2].encode() != report:
                raise ValueError("report boundary mismatch")
            rows = [parse(line) for line in receipts.splitlines()]
            order = replay(records, parse(state), rows, requests)
            check_clients(rows, clients)
            return order
        else:
            raise ValueError("unrecognized command")
    raise ValueError("missing submission")
