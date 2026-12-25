"""Inert normalized-stream fixtures only."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ..schema import Edge, Node, Provenance, Role
from . import stream


DAY = "2024-02-29"
NODES = (Node("a", "left", "one"), Node("b", "right", "two"))
EDGE = Edge("e", "a", "points", "b", DAY, DAY, DAY, ("unit",))
PIN = Provenance("a" * 64, "/0")
FACT = (EDGE, PIN)


def line(obj):
    return json.dumps(obj).encode() + b"\n"


N = b"".join(line({"node": asdict(node)}) for node in NODES)
E = line({"edge": asdict(EDGE), "provenance": {"sha256": PIN.sha256, "locator": PIN.locator}})


class Assembly(unittest.TestCase):
    def test_directed_three_hop_chain(self):
        nodes = (*NODES, Node("c", "middle", "three"), Node("d", "end", "four"))
        edges = (EDGE, replace(EDGE, id="f", source="b", relation="links", target="c"),
                 replace(EDGE, id="g", source="c", relation="joins", target="d"))
        snapshot = stream.assemble(nodes, ((e, PIN) for e in edges), DAY)
        self.assertEqual(snapshot.edges, edges)
        self.assertEqual(snapshot.roles, (Role("left", "points", "right"),
                                          Role("right", "links", "middle"),
                                          Role("middle", "joins", "end")))

    def test_isolated_source_units(self):
        for kind in ("filing", "document", "notice", "source", "record", "read", "file",
                     "page", "Public_FILING-unit", "a/PaGe"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                stream.assemble([replace(NODES[0], kind=kind)], [], DAY)

    def test_token_boundaries_and_interval_support(self):
        for key in ("id", "kind", "canonical"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                stream.assemble([replace(NODES[0], **{key: " padded"})], [], DAY)
        for key, value in (("id", "e "), ("relation", "\tpoints"), ("reads", ("unit\n",))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                stream.assemble(NODES, [(replace(EDGE, **{key: value}), PIN)], DAY)
        for edge, pin in ((EDGE, replace(PIN, locator="/0 ")),
                          (EDGE, replace(PIN, open_evidence="/1")),
                          (replace(EDGE, end=None), replace(PIN, open_evidence=" /1"))):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                stream.assemble(NODES, [(edge, pin)], DAY)

    def test_retention_and_parallel_ids(self):
        future = replace(EDGE, id="future", published="2025-01-01", start="2025-01-01", end=None)
        expired = replace(EDGE, id="past", start="2001-01-01", end="2001-01-02")
        parallel = replace(EDGE, id="parallel")
        support = replace(PIN, open_evidence="/1")
        facts = [FACT, FACT, (parallel, PIN), (expired, PIN), (future, support)]
        snapshot = stream.assemble(iter(NODES), iter(facts), DAY)
        self.assertEqual(snapshot.nodes, NODES)
        self.assertEqual(snapshot.edges, (EDGE, parallel, expired, future))
        self.assertEqual(snapshot.provenance, {e.id: p for e, p in facts})
        self.assertEqual(snapshot.roles, (Role("left", "points", "right"),))
        self.assertEqual(snapshot.cutoff, DAY)

    def test_identity_and_conflicts(self):
        for node in (NODES[0], replace(NODES[1], canonical="one"), replace(NODES[1], kind=" "),
                     replace(NODES[1], id=""), replace(NODES[1], canonical=None)):
            with self.subTest(node=node), self.assertRaises(ValueError):
                stream.assemble([NODES[0], node], [], DAY)
        for pair in ((replace(EDGE, reads=("new",)), PIN), (EDGE, replace(PIN, locator="/1"))):
            with self.assertRaises(ValueError):
                stream.assemble(NODES, [FACT, pair], DAY)

    def test_invalid_facts(self):
        for key, values in dict(source=["b", "missing"], target=["missing"], relation=[" "],
                                id=[""], start=["2023-02-29", "20240229"], end=["2024-02-28", None],
                                published=["2024-02-29T00:00:00Z"],
                                reads=[(), ("r", "r"), ("",), (1,), ["r"]]).items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    stream.assemble(NODES, [(replace(EDGE, **{key: value}), PIN)], DAY)
        for pin in (replace(PIN, sha256="x" * 64), replace(PIN, locator=""),
                    replace(PIN, open_evidence=" ")):
            with self.assertRaises(ValueError):
                stream.assemble(NODES, [(EDGE, pin)], DAY)
        with self.assertRaises(ValueError):
            stream.assemble(NODES, [], "2024-W09-4")

    def test_raw_limits_stop_consumption(self):
        def bounded(items):
            yield from items
            self.fail("consumed beyond first excess record")

        self.assertEqual((stream.MAX_NODES, stream.MAX_FACTS), (100_000, 500_000))
        with patch.multiple(stream, MAX_NODES=2, MAX_FACTS=2):
            stream.assemble(NODES, [FACT, FACT], DAY)
            with self.assertRaisesRegex(ValueError, "node limit"):
                stream.assemble(bounded([*NODES, Node("c", "left", "three")]), [], DAY)
            with self.assertRaisesRegex(ValueError, "fact limit"):
                stream.assemble(NODES, bounded([FACT] * 3), DAY)


class Normalized(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "input"

    def read(self, raw, **changes):
        self.path.write_bytes(raw)
        pins = dict(sha256=sha256(raw).hexdigest(), size=len(raw), cutoff=DAY)
        return stream.read_normalized(self.path, **(pins | changes))

    def test_valid_and_limits(self):
        expected = stream.assemble(NODES, [FACT], DAY)
        self.assertEqual(self.read(N + E + E.rstrip()), expected)
        self.assertEqual((stream.MAX_LINE, stream.MAX_FILE), (65536, 67108864))
        padded = N + b" " * (65536 - len(E)) + E
        self.assertEqual(self.read(padded), expected)
        with self.assertRaises(ValueError):
            self.read(N + b" " * 65536 + E)
        with patch.object(stream, "MAX_FACTS", 1), self.assertRaises(ValueError):
            self.read(N + E + E)

    def test_bad_bytes_fields_and_order(self):
        for i, raw in enumerate((
            b"\xff", b"\n", b"[]", b'{"node":{},"node":{}}',
            N.replace(b'"id":', b'"id":"extra","id":'), N.replace(b'"kind":', b'"extra":1,"kind":'),
            E + N, N + E + line({"node": asdict(Node("c", "left", "three"))}),
            N + E.replace(b'["unit"]', b'"unit"'), N + E.replace(b'"locator"', b'"other"'),
            N + E.replace(b'"edge":', b'"extra":1,"edge":'),
            N + E.replace(b'"unit"', b'NaN'), N + E.replace(b'"unit"', b'"\\ud800"'),
        )):
            with self.subTest(index=i), self.assertRaises(ValueError):
                self.read(raw)

    def test_pins_and_file_type(self):
        raw = N + E
        for changes in (dict(size=0), dict(size=True), dict(size=67108865),
                        dict(sha256="b" * 64), dict(sha256="")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.read(raw, **changes)
        link = self.path.with_name("link")
        link.symlink_to(self.path)
        for path in (link, self.path.parent):
            with self.assertRaises(ValueError):
                stream.read_normalized(path, sha256=sha256(raw).hexdigest(), size=len(raw), cutoff=DAY)
