"""Loopback fixture for trusted callers. The temporary stage is not a sandbox."""

import ast
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from .service import serve

DEFAULT_READER = Path(__file__).resolve().parents[1] / "access" / "read.py"


def _require_authority():
    """Consult shared admission, then permanently reject this unbound route."""
    try:
        from . import authority
        authority.deny_unbound("runtime")
    except (ImportError, AttributeError, TypeError) as exc:
        raise PermissionError("Runtime authority unavailable") from exc
    raise PermissionError("Unbound archive access is disabled")


def _stage_reader(reader, destination, host, port):
    _require_authority()
    # Preserve the supplied source, including comments and formatting. AST offsets
    # count UTF-8 bytes, so replace only the two declared default literals.
    source = reader.read_bytes()
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    edits = []
    for entry in ("read", "request"):
        function, = (node for node in tree.body
                     if isinstance(node, ast.FunctionDef) and node.name == entry)
        args = function.args
        defaults = dict(zip(reversed([arg.arg for arg in args.args]), reversed(args.defaults)))
        defaults.update(zip((arg.arg for arg in args.kwonlyargs), args.kw_defaults))
        for name, expected, value in (("host", "archive", host), ("port", 8080, port)):
            node = defaults.get(name)
            if not isinstance(node, ast.Constant) or node.value != expected:
                raise ValueError("Unexpected reader defaults")
            start = sum(map(len, lines[:node.lineno - 1])) + node.col_offset
            end = sum(map(len, lines[:node.end_lineno - 1])) + node.end_col_offset
            edits.append((start, end, json.dumps(value).encode()))
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    destination.write_bytes(source)
    namespace = {"__name__": "reader", "__file__": str(destination)}
    exec(compile(source, str(destination), "exec"), namespace)
    return namespace["read"], namespace["request"]


def trial(index, records, on_close=None, *, reader=DEFAULT_READER):
    """Expose a public stage and separate host paths until the seal returns."""
    _require_authority()

    @contextmanager
    def session_context():
        ids = [doc["id"] for doc in index["documents"]]
        if len(ids) != len(set(ids)) or set(ids) != set(records):
            raise ValueError("Index and archive IDs must correspond one to one")
        if set(index) != {"documents"} or any(
            set(doc) != {"id", "title", "source"} or
            not all(isinstance(value, str) for value in doc.values())
            for doc in index["documents"]
        ) or not all(isinstance(body, str) for body in records.values()):
            raise ValueError("Invalid public index or archive")
        with TemporaryDirectory(dir="/tmp") as stage, TemporaryDirectory() as private:
            app = Path(stage)
            directory = Path(private)
            (app / "index.json").write_bytes(json.dumps(index, indent=2).encode())
            session = None
            try:
                with serve(records, directory) as (host, port):
                    read, request = _stage_reader(Path(reader), app / "read.py", host, port)
                    session = SimpleNamespace(app=app, state=directory / "state.json",
                                              receipts=directory / "receipts.jsonl",
                                              errors=directory / "errors.jsonl",
                                              read=read, request=request)
                    yield session
            finally:
                if session is not None and on_close is not None:
                    on_close(session)

    return session_context()
