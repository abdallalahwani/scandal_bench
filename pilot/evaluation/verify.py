"""Private Harbor mechanics only. No semantic assessment or delivery inference."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat

ID = re.compile(r"D[0-9]{2,}")
CITATION = re.compile(r"\[(D[0-9]{2,})\]")
BUDGET = 12


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular(path):
    """Do not follow a submission symlink or block opening a FIFO."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "expected a regular file")
        return stream.read()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def record_ids(index):
    require(isinstance(index, dict) and set(index) == {"documents"}, "invalid index")
    rows = index["documents"]
    require(isinstance(rows, list) and rows, "empty or invalid index")
    ids = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"id", "title", "source"}
                and all(isinstance(v, str) for v in row.values())
                and ID.fullmatch(row["id"]) and row["id"] not in ids, "invalid record")
        ids.add(row["id"])
    return ids


def replay(state, ids):
    require(isinstance(state, dict) and set(state) == {"seen", "order", "actions"}
            and isinstance(state["actions"], list), "invalid snapshot")
    order = []
    for event in state["actions"]:
        require(isinstance(event, dict) and set(event) == {
            "id", "status", "remaining", "repeat", "response_sha256"
        }, "invalid action")
        key = event["id"]
        digest = event["response_sha256"]
        require(isinstance(key, str) and type(event["status"]) is int
                and type(event["remaining"]) is int and isinstance(digest, str)
                and re.fullmatch("[0-9a-f]{64}", digest), "invalid action metadata")
        repeat = key in order
        if key not in ids:
            expected = 404
        elif not repeat and len(order) == BUDGET:
            expected = 409
        else:
            expected = 200
            if not repeat:
                order.append(key)
        require(event["repeat"] is repeat and event["status"] == expected
                and event["remaining"] == BUDGET - len(order), "invalid read accounting")
    require(state["order"] == order and state["seen"] == sorted(order), "inconsistent snapshot")
    return order


def evaluate(text, order):
    # Literal ID tokens in the submitted source. Count even quoted IDs for access.
    citations = CITATION.findall(text)
    # Ignore Markdown list numbers, including quoted and nested items.
    # Split before matching so whitespace cannot consume the next line.
    prose = "\n".join(
        re.sub(r"^\s*(?:(?:>|[-+*]|[0-9]+[.)](?=\s))\s*)+", "", line)
        for line in text.splitlines()
    )
    checks = {
        "report": bool(text.strip()),
        "text": any(c.isalnum() for c in CITATION.sub("", prose)),
        "cited": bool(citations),
        "opened": set(citations).issubset(order),
    }
    return checks, citations


def write_private(path, data):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)


def verify(report_file, logs, state_file=Path("/run/archive/state.json"),
           index_file=Path("/app/index.json")):
    """Use a fresh private logs directory. Invalid trusted inputs abort scoring."""
    logs = Path(logs)
    reward = logs / "reward.txt"
    outputs = (reward, logs / "checks.json", logs / "state.json")
    require(not logs.is_symlink(), "expected a private logs directory")
    # Never follow the untrusted report leaf, even for absent-path comparisons.
    sources = [Path(p) for p in (state_file, index_file, report_file)]
    reserved = {p.parent.resolve() / p.name for p in sources}
    for output in outputs:
        require(not os.path.lexists(output), "refusing to reuse verifier outputs")
        require(logs.resolve() / output.name not in reserved, "output aliases input")
    index = regular(index_file)
    state = regular(state_file)
    order = replay(parse(state), record_ids(parse(index)))
    report = None
    try:
        report = regular(report_file)
        text = report.decode("utf-8")
    except (FileNotFoundError, IsADirectoryError, ValueError):
        text = ""
    except OSError:
        if not Path(report_file).is_symlink():
            raise
        text = ""
    checks, citations = evaluate(text, order)
    details = {
        "scope": "mechanics only",
        "checks": checks,
        "reads": len(order),
        "first_open_order": order,
        "citations": citations,
        "report_sha256": hashlib.sha256(report).hexdigest() if report is not None else None,
        "index_sha256": hashlib.sha256(index).hexdigest(),
        "state_sha256": hashlib.sha256(state).hexdigest(),
    }
    logs.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private(outputs[2], state)
    write_private(outputs[1], json.dumps(details, sort_keys=True).encode())
    score = int(all(checks.values()))
    write_private(reward, f"{score}\n".encode())
    return score


if __name__ == "__main__":
    verify("/app/report.md", "/logs/verifier")
