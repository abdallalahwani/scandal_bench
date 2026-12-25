"""Synthetic inventory tests. No adapter, discovery, or external inputs."""
from dataclasses import replace
from hashlib import sha256
import sqlite3
import unittest

from .schema import Edge, Node, Provenance, Role, Source
from .store import build


DAY = "2000-02-29"
NODES = tuple(Node(k, t, k) for k, t in zip("ABCDE", "XXYYY"))
ROLES = (Role("X", "r", "Y"), Role("Y", "s", "X"), Role("X", "t", "X"))
EDGE = Edge("e", "A", "r", "C", DAY, None, DAY, ("u", "v"))
PIN = Provenance("a" * 64, "L", "O")


def fixture(*edges, nodes=NODES, roles=ROLES):
    def facts():
        for edge in edges:
            yield edge, PIN if edge.end is None else replace(PIN, open_evidence=None), "F"
    return Source(DAY, roles, iter(nodes), facts(), {})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def rows(self, sql):
        return [tuple(row) for row in self.db.execute(sql)]

    def test_single_pass_global_profiles_parallel_and_reverse(self):
        phases = []
        def nodes():
            yield from NODES
            yield NODES[0]
            phases.append("nodes")
        def facts():
            self.assertEqual(phases, ["nodes"])
            yield from fixture(
                EDGE, replace(EDGE, id="p"), replace(EDGE, id="q", target="D"),
                replace(EDGE, id="x", source="C", relation="s", target="A"),
                replace(EDGE, id="z", relation="t", target="B", end=DAY)
            ).facts
            phases.append("facts")
        receipt = build(self.db, Source(DAY, ROLES, nodes(), facts(), {}))
        self.assertIs(self.db.row_factory, sqlite3.Row)
        self.assertEqual(phases, ["nodes", "facts"])
        self.assertEqual(receipt, {"counts": dict(input_nodes=6, duplicate_nodes=1,
                         excluded_nodes=0, input_edges=5, nodes=5, edges=5, neighbors=6,
                         roles=3, inactive_edges=0,
                         observed=6), "rejections": {}})
        self.assertEqual(self.rows("SELECT * FROM meta ORDER BY key"), [("cutoff", DAY), ("rejections", "{}"), ("unresolved", "0")])
        self.assertEqual(self.rows("SELECT degree,profile FROM nodes WHERE id='A'"),
                         [(3, '[["in","s","Y",1],["out","r","Y",2],["out","t","X",1]]')])
        self.assertEqual(self.rows("SELECT degree,profile FROM nodes WHERE id='E'"), [(0, "[]")])
        self.assertEqual(self.rows("SELECT reads,sha256,locator,open_evidence,family "
                                   "FROM edges WHERE id='e'"),
                         [('["u","v"]', PIN.sha256, "L", "O", "F")])
        for key, part in self.rows("SELECT id,part FROM nodes"):
            self.assertEqual(part, int(sha256(key.encode()).hexdigest()[:8], 16) & 0x7fffffff)
        self.assertEqual(self.rows("SELECT * FROM neighbors ORDER BY source,target"),
                         self.rows("SELECT * FROM observed ORDER BY source,target"))
        for index, columns in (("edges_role", ("relation", "source", "target")),
                               ("edges_target", ("target", "relation", "source"))):
            self.assertEqual(tuple(r[2] for r in self.rows(f"PRAGMA index_info({index})")), columns)

    def test_exclusions_by_publication_and_activity(self):
        rows = [
            replace(EDGE, id="1", start="2000-02-01", end="2000-02-28"),
            replace(EDGE, id="2", target="D", relation="z"),
            replace(EDGE, id="3", target="E", start="2000-02-30"),
            replace(EDGE, id="4", source="B", start="2000-03-01"),
            replace(EDGE, id="5", source="B", target="D", published=""),
            replace(EDGE, id="6", source="B", target="E", published="2000-03-01"),
            replace(EDGE, id="7", source="A", target="A"),
        ]
        receipt = build(self.db, fixture(*rows))
        self.assertEqual(receipt["rejections"], dict(expired=1, invalid_role=1, invalid_date=1,
                         future_start=1, unknown_publication=1, future_publication=1, self=1))
        self.assertEqual(receipt["counts"]["edges"], 0)
        expected = {("A", "C"), ("A", "D"), ("A", "E"), ("B", "C")}
        self.assertEqual(set(self.rows("SELECT * FROM observed")),
                         expected | {(b, a) for a, b in expected})
        self.assertFalse(self.rows("SELECT * FROM neighbors"))

    def test_ambiguous_and_late_alias(self):
        nodes = NODES + (Node("F", "Y", "D"), Node("G", "file", "G"))
        receipt = build(self.db, fixture(
            EDGE, replace(EDGE, id="y", source="B", target="D"),
            replace(EDGE, id="z", relation="same_as", target="B"), nodes=nodes))
        self.assertEqual(self.rows("SELECT id FROM nodes ORDER BY id"), [("C",), ("E",)])
        self.assertEqual(receipt["counts"]["excluded_nodes"], 5)
        self.assertEqual(receipt["rejections"], {"alias": 1, "excluded_endpoint": 2})

    def test_invalid_proof_and_timing(self):
        bad = [(EDGE, replace(PIN, open_evidence=None), "F"),
               (replace(EDGE, id="b"), replace(PIN, sha256="Z" * 64), "F"),
               (replace(EDGE, id="c", reads=("u", "u")), PIN, "F"),
               (replace(EDGE, id="d", end="2000-02-28"), PIN, "F"),
               (replace(EDGE, id="f", target="Z"), PIN, "F"),
               (replace(EDGE, id="g"), PIN, " ")]
        receipt = build(self.db, Source(DAY, ROLES, NODES, iter(bad), {}))
        self.assertEqual(receipt["rejections"], dict(invalid_open_evidence=1,
                         invalid_provenance=2, invalid_reads=1, invalid_interval=1,
                         missing_endpoint=1))
        self.assertFalse(self.rows("SELECT * FROM edges"))

    def test_atomic_invalid_and_conflicting_inputs(self):
        self.db.execute("BEGIN")
        self.db.execute("CREATE TABLE untouched(k)")
        for src in (fixture(EDGE, EDGE), fixture(nodes=NODES + (Node("A", "Y", "A"),)),
                    fixture(roles=(Role("filing", "r", "Y"),)),
                    replace(fixture(), cutoff="2000-02-30")):
            with self.assertRaises(ValueError):
                build(self.db, src)
            self.assertEqual(self.rows("SELECT name FROM sqlite_master WHERE type='table'"),
                             [("untouched",)])
        build(self.db, fixture(EDGE))
        self.assertTrue(self.db.in_transaction)
        with self.assertRaises(sqlite3.OperationalError):
            build(self.db, fixture())
        self.assertEqual(self.rows("SELECT id FROM edges"), [("e",)])

    def test_order_independence_and_global_hub(self):
        nodes = (NODES[0],) + tuple(Node(str(i), "Y", str(i)) for i in range(150))
        edges = tuple(replace(EDGE, id=str(i), target=str(i)) for i in range(150))
        receipt = build(self.db, fixture(*edges, nodes=nodes))
        self.assertEqual(self.rows("SELECT degree,profile FROM nodes WHERE id='A'"),
                         [(150, '[["out","r","Y",150]]')])
        other = sqlite3.connect(":memory:")
        self.addCleanup(other.close)
        self.assertEqual(build(other, fixture(*edges[::-1], nodes=nodes[::-1])), receipt)
        for table in ("nodes", "edges", "observed", "neighbors"):
            sql = f"SELECT * FROM {table} ORDER BY 1,2"
            self.assertEqual(self.rows(sql), [tuple(row) for row in other.execute(sql)])

    def test_inactive_schema_roles_and_publication(self):
        expired = replace(EDGE, id="a", start="2000-01-01", end="2000-02-28")
        pending = replace(EDGE, id="b", target="D", start="2000-03-01")
        hidden = replace(expired, id="c", target="E", published="2000-03-01")
        invalid = replace(pending, id="d", target="E", reads=())
        receipt = build(self.db, fixture(expired, pending, hidden, invalid))
        self.assertEqual(self.rows("PRAGMA table_info(edges)"),
                         self.rows("PRAGMA table_info(inactive_edges)"))
        self.assertEqual(self.rows("SELECT * FROM roles ORDER BY 1,2,3"),
                         [("X", "r", "Y"), ("X", "t", "X"), ("Y", "s", "X")])
        self.assertEqual(self.rows("SELECT id,sha256,locator,open_evidence,family "
                                   "FROM inactive_edges ORDER BY id"),
                         [("a", PIN.sha256, "L", None, "F"), ("b", PIN.sha256, "L", "O", "F")])
        self.assertEqual(receipt["counts"]["inactive_edges"], 2)
        self.assertEqual(receipt["counts"]["observed"], 6)
        self.assertEqual(receipt["rejections"], dict(expired=1, future_start=1,
                         future_publication=1, invalid_reads=1))
        self.assertEqual(self.rows("SELECT DISTINCT degree,profile FROM nodes"), [(0, "[]")])

    def test_reserved_identifiers_never_enter_inventory(self):
        for src in (fixture(replace(EDGE, id="@virtual")),
                    fixture(replace(EDGE, id="@virtual", start="2000-03-01")),
                    fixture(replace(EDGE, target="@virtual")),
                    fixture(nodes=(Node("@virtual", "X", "A"),)),
                    fixture(roles=(Role("X", "@virtual", "Y"),))):
            with self.assertRaises(ValueError):
                build(self.db, src)
            self.assertFalse(self.rows("SELECT name FROM sqlite_master WHERE type='table'"))
        receipt = build(self.db, fixture(replace(EDGE, reads=("@virtual",))))
        self.assertEqual(receipt["rejections"], {"invalid_reads": 1})
        self.assertEqual(self.rows("SELECT * FROM observed ORDER BY source"),
                         [("A", "C"), ("C", "A")])

    def test_inactive_role_filter_and_unknown_publication(self):
        row = replace(EDGE, start="2000-01-01", end="2000-01-02")
        result = build(self.db, fixture(
            replace(row, relation="unknown"),
            replace(row, id="y", target="E", published=None),
            replace(row, id="z", target="D", published="2000-02-30")))
        self.assertEqual(result["rejections"], {"invalid_role": 1, "unknown_publication": 2})
        self.assertFalse(self.rows("SELECT * FROM inactive_edges"))
        self.assertEqual(self.rows("SELECT * FROM observed ORDER BY source"),
                         [("A", "C"), ("C", "A")])

    def test_malformed_public_dyads_only_block(self):
        facts = [(EDGE, replace(PIN, open_evidence=None), "F"),
                 (replace(EDGE, id="a", target="D", reads=()), PIN, "F"),
                 (replace(EDGE, id="b", target="E", start="?"), PIN, "F"),
                 (replace(EDGE, id="c", source="B", published=None, reads=()), PIN, "F"),
                 (replace(EDGE, id="d", source="B", published="2000-03-01"), None, "F")]
        result = build(self.db, Source(DAY, ROLES, NODES, facts, {}))
        self.assertEqual(result["counts"]["edges"], 0)
        self.assertEqual(result["counts"]["inactive_edges"], 0)
        self.assertEqual(result["counts"]["neighbors"], 0)
        self.assertEqual(set(self.rows("SELECT * FROM observed")),
                         {(a, b) for k in "CDE" for a, b in (("A", k), (k, "A"))})
        self.assertEqual(dict(self.rows("SELECT * FROM meta"))["unresolved"], "4")

    def test_invalid_alias_cannot_exclude_a_valid_neighbor(self):
        alias = replace(EDGE, id="z", relation="alias", target="B")
        facts = [(EDGE, PIN, "F"), (alias, replace(PIN, sha256="x"), "F"),
                 (replace(alias, id="y", target="Z"), PIN, "F"),
                 (replace(alias, id="x", target="D"), PIN, "F"),
                 (replace(alias, id="w", target="G"), PIN, "F")]
        nodes = NODES + (Node("F", "Y", "D"), Node("G", "file", "G"))
        result = build(self.db, Source(DAY, ROLES, nodes, facts, {}))
        self.assertEqual(result["rejections"], dict(invalid_provenance=1,
                         missing_endpoint=1, excluded_endpoint=2))
        self.assertEqual(self.rows("SELECT id FROM edges"), [("e",)])
        self.assertEqual(self.rows("SELECT id FROM nodes ORDER BY id"), [("A",), ("B",), ("C",), ("E",)])
        self.assertEqual(set(self.rows("SELECT * FROM observed")),
                         {("A", "B"), ("B", "A"), ("A", "C"), ("C", "A")})
