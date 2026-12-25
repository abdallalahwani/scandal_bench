"""Materialize one approved public view into a fresh private Harbor task."""
import json
import re
from pathlib import Path
from shutil import copyfile

from . import authority

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"


def package(destination, index, records, *, instruction, reader, verifier):
    """Use reviewed inputs only. Caller owns the private task and release checks."""
    authority.deny_unbound("package")
    if "research simulation" not in instruction.casefold():
        raise ValueError("Missing simulation notice")
    if set(index) != {"documents"} or any(
        set(row) != {"id", "title", "source"} or not all(
            isinstance(v, str) and v.strip() for v in row.values()
        ) for row in index["documents"]
    ):
        raise ValueError("Unexpected public metadata")
    ids = [row["id"] for row in index["documents"]]
    if (not ids or any(not re.fullmatch(r"D[0-9]{2,}", k) for k in ids)
            or len(set(ids)) != len(ids) or set(ids) != set(records)
            or not all(isinstance(v, str) and v.strip() for v in records.values())):
        raise ValueError("Invalid public record set")

    task = Path(destination)
    task.mkdir(mode=0o700)
    env = task / "environment"
    public, archive, tests = env / "public", env / "archive", task / "tests"
    for directory in (env, public, archive, tests):
        directory.mkdir()
    (task / "instruction.md").write_text(instruction, encoding="utf-8")
    copyfile(TEMPLATES / "task.toml", task / "task.toml")
    copyfile(TEMPLATES / "docker-compose.yaml", env / "docker-compose.yaml")
    for directory in (public, archive):
        copyfile(TEMPLATES / (directory.name + ".Dockerfile"), directory / "Dockerfile")
    copyfile(reader, public / "read.py")
    (public / "index.json").write_bytes(json.dumps(index, indent=2).encode())
    copyfile(HERE / "service.py", archive / "service.py")
    (archive / "records.json").write_bytes(json.dumps(records, sort_keys=True).encode())
    copyfile(verifier, tests / "check.py")
    copyfile(TEMPLATES / "seal.py", tests / "seal.py")
    copyfile(TEMPLATES / "retain.py", tests / "retain.py")
    copyfile(TEMPLATES / "test.sh", tests / "test.sh")
    (tests / "test.sh").chmod(0o755)
    return task
