"""Keep exactly the submitted bytes and private upstream receipts for host audit."""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat


def _require_authority():
    # Detached templates have no independent host trust root.
    raise PermissionError("Retired verifier entry point")


def retain(app, archive, logs):
    _require_authority()
    details = json.loads((logs / "checks.json").read_bytes())
    if details["report_sha256"] is not None:
        fd = os.open(app / "report.md", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Irregular submission")
            data = stream.read()
        if hashlib.sha256(data).hexdigest() != details["report_sha256"]:
            raise ValueError("Submission changed")
        with (logs / "report.md").open("xb") as out:
            out.write(data)
    if (archive / "errors.jsonl").exists() or (archive / "state.tmp").exists():
        raise ValueError("Archive failure")
    recorded = (logs / "state.json").read_bytes()
    receipts = (archive / "receipts.jsonl").read_bytes()
    actions = json.loads(recorded)["actions"]
    if (archive / "state.json").read_bytes() != recorded or len(receipts.splitlines()) != len(actions):
        raise ValueError("Archive changed or receipt missing")
    for i, line in enumerate(receipts.splitlines(), 1):
        receipt = json.loads(line)
        raw = base64.b64decode(receipt.pop("response_b64"), validate=True)
        if (receipt != dict(actions[i - 1], ordinal=i)
                or hashlib.sha256(raw).hexdigest() != receipt["response_sha256"]):
            raise ValueError("Receipt mismatch")
    with (logs / "receipts.jsonl").open("xb") as out:
        out.write(receipts)


if __name__ == "__main__":
    _require_authority()
    logs = Path("/logs/verifier")
    try:
        retain(Path("/app"), Path("/run/archive"), logs)
    except Exception:
        (logs / "reward.txt").unlink(missing_ok=True)
        raise
