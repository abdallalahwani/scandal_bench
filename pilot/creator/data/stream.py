"""Bounded host-side ingestion. The caller supplies independent file pins and authorization."""

from collections.abc import Iterable
from datetime import date
from hashlib import sha256 as digest
import json
import os
from pathlib import Path
import re
import stat

from ..schema import Edge, Node, Provenance, Role, Snapshot


MAX_NODES = 100_000
MAX_FACTS = 500_000
MAX_LINE = 64 * 1024
MAX_FILE = 64 * 1024 * 1024
_SOURCE_KINDS = frozenset({
    "filing", "document", "notice", "source", "record", "read", "file", "page"
})


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _text(value):
    _require(type(value) is str and value and value.strip() == value, "invalid token")
    value.encode("utf-8")
    return value


def _day(value):
    _require(date.fromisoformat(_text(value)).isoformat() == value, "expected YYYY-MM-DD")


def _hash(value):
    _require(re.fullmatch("[0-9a-f]{64}", _text(value)), "expected lowercase SHA-256")


class _Builder:
    def __init__(self, cutoff):
        _day(cutoff)
        self.cutoff = cutoff
        self.nodes = {}
        self.canonical = set()
        self.edges = {}
        self.provenance = {}
        self.roles = {}
        self.raw_facts = 0

    def node(self, node):
        _require(len(self.nodes) < MAX_NODES, "node limit exceeded")
        _require(not self.raw_facts and type(node) is Node, "expected node before facts")
        tokens = re.split(r"[^a-z0-9]+", _text(node.kind).casefold())
        _require(_SOURCE_KINDS.isdisjoint(tokens), "source unit cannot be a node")
        _require(_text(node.id) not in self.nodes, "duplicate node ID")
        _require(_text(node.canonical) not in self.canonical, "duplicate canonical ID")
        self.nodes[node.id] = node
        self.canonical.add(node.canonical)

    def fact(self, pair):
        self.raw_facts += 1
        _require(self.raw_facts <= MAX_FACTS, "fact limit exceeded")
        _require(type(pair) is tuple and len(pair) == 2, "expected fact pair")
        edge, pin = pair
        _require(type(edge) is Edge and type(pin) is Provenance, "invalid fact types")
        _text(edge.id)
        _text(edge.relation)
        _require(_text(edge.source) in self.nodes and _text(edge.target) in self.nodes
                 and edge.source != edge.target, "invalid endpoints")
        _day(edge.start)
        _day(edge.published)
        if edge.end is not None:
            _day(edge.end)
            _require(edge.start <= edge.end, "reversed interval")
            _require(pin.open_evidence is None, "open evidence on closed interval")
        else:
            _text(pin.open_evidence)
        _hash(pin.sha256)
        _text(pin.locator)
        _require(type(edge.reads) is tuple and edge.reads, "expected nonempty reads tuple")
        seen = set()
        for read in edge.reads:
            _require(_text(read) not in seen, "duplicate read ID")
            seen.add(read)
        if edge.id in self.edges:
            _require(self.edges[edge.id] == edge and self.provenance[edge.id] == pin,
                     "conflicting fact ID")
            return
        self.edges[edge.id] = edge
        self.provenance[edge.id] = pin
        role = Role(self.nodes[edge.source].kind, edge.relation, self.nodes[edge.target].kind)
        self.roles[role] = None

    def finish(self):
        return Snapshot(tuple(self.nodes.values()), tuple(self.edges.values()), self.cutoff,
                        self.provenance, tuple(self.roles))


def assemble(nodes: Iterable[Node], facts: Iterable[tuple[Edge, Provenance]], cutoff: str) -> Snapshot:
    builder = _Builder(cutoff)
    for node in nodes:
        builder.node(node)
    for fact in facts:
        builder.fact(fact)
    return builder.finish()


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def _record(builder, raw):
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError as exc:
        raise ValueError("excessive JSON nesting") from exc
    _require(type(obj) is dict, "expected JSON object")
    if obj.keys() == {"node"}:
        node = obj["node"]
        _require(type(node) is dict and node.keys() == {"id", "kind", "canonical"},
                 "invalid node fields")
        builder.node(Node(**node))
        return
    _require(obj.keys() == {"edge", "provenance"}, "invalid record fields")
    edge, pin = obj["edge"], obj["provenance"]
    _require(type(edge) is dict and edge.keys() == {
        "id", "source", "relation", "target", "start", "end", "published", "reads"
    } and type(edge["reads"]) is list, "invalid edge fields")
    _require(type(pin) is dict and pin.keys() in (
        {"sha256", "locator"}, {"sha256", "locator", "open_evidence"}
    ), "invalid provenance fields")
    edge["reads"] = tuple(edge["reads"])
    builder.fact((Edge(**edge), Provenance(**pin)))


def read_normalized(path: Path, *, sha256: str, size: int, cutoff: str) -> Snapshot:
    """Read a pinned JSONL stream. Line limits include any terminating newline."""
    _hash(sha256)
    _require(type(size) is int and 0 <= size <= MAX_FILE, "invalid file size")
    builder = _Builder(cutoff)
    checksum = digest()
    count = 0
    _require(stat.S_ISREG(path.lstat().st_mode), "expected regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and info.st_size == size, "invalid file or size")
        while raw := stream.readline(MAX_LINE + 1):
            count += len(raw)
            _require(count <= size and len(raw) <= MAX_LINE, "stream exceeds limit")
            checksum.update(raw)
            _record(builder, raw)
        _require(count == size and checksum.hexdigest() == sha256, "file pin mismatch")
    return builder.finish()
