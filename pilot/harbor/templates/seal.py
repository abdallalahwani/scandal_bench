"""Root verifier only. Save failed evidence before automatic container cleanup."""
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys


def _require_authority():
    # Detached templates have no independent host trust root.
    raise PermissionError("Retired verifier entry point")


def seal(archive):
    _require_authority()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control:
        control.settimeout(20)
        control.connect(str(archive / "seal.sock"))
        control.sendall(b"seal\n")
        with control.makefile("rb") as response:
            if response.readline(16) != b"sealed\n":
                raise RuntimeError("Archive did not seal")
    if (archive / "errors.jsonl").exists() or (archive / "state.tmp").exists():
        raise RuntimeError("Archive reported failure")


def preserve_failure(app, archive, logs, stage):
    _require_authority()
    (logs / "reward.txt").unlink(missing_ok=True)
    (logs / "failure.txt").write_text(stage + "\n")
    files = [app / "report.md"] + [archive / name for name in (
        "errors.jsonl", "state.json", "receipts.jsonl", "state.tmp")]
    for source in files:
        try:
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                with (logs / ("failed-" + source.name)).open("xb") as output:
                    shutil.copyfileobj(stream, output)
        except FileNotFoundError:
            continue
        except OSError:
            with (logs / "failure.txt").open("a") as note:
                note.write("Could not preserve " + source.name + "\n")


def verify_and_retain(app, archive, logs):
    _require_authority()
    stage = "seal"
    try:
        seal(archive)
        for stage in ("check.py", "retain.py"):
            subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).with_name(stage))],
                           check=True)
    except Exception:
        preserve_failure(app, archive, logs, stage)
        raise


if __name__ == "__main__":
    verify_and_retain(Path("/app"), Path("/run/archive"), Path("/logs/verifier"))
