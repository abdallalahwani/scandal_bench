"""Inert graph controls. Degree limits test admission, not traversal complexity."""
import unittest
from dataclasses import replace
from hashlib import sha256

from pilot.creator.graph import Graph
from pilot.creator.schema import Edge, Node, Provenance, Role, Snapshot


BEFORE, DAY, AFTER = "2000-02-28", "2000-02-29", "2000-03-01"


SUPPLIER = "framework_supplier_of"
BUYER = "framework_buyer_for"
ROLES = (Role("supplier", SUPPLIER, "lot"), Role("buyer", BUYER, "lot"))


def nodes(*ids, kind="supplier"):
    return tuple(Node(key, kind, key) for key in ids)


def claim(key, source, target, relation=SUPPLIER):
    return Edge(key, source, relation, target, BEFORE, AFTER, BEFORE, (f"u-{key}",))


def fixture(entities, edges):
    provenance = {
        edge.id: Provenance(sha256(edge.id.encode("utf-8")).hexdigest(), f"edge:{edge.id}")
        for edge in edges
    }
    return Snapshot(entities, edges, DAY, provenance, ROLES)


class GraphTests(unittest.TestCase):
    def check_incidence(self, graph, key, degree, *expected):
        actual = graph.incident(key)
        self.assertIsInstance(actual, tuple)
        self.assertCountEqual(actual, expected)
        self.assertEqual(graph.degree(key), degree)

    def test_directed_typed_claims_and_distinct_neighbors(self):
        first = replace(claim("1", "a", "b"), reads=("u1", "u2"))
        parallel = claim("2", "a", "b")
        buyer = claim("3", "c", "b", BUYER)
        valid = (first, parallel, buyer)
        invalid = (claim("4", "b", "a"), claim("5", "b", "c", BUYER),
                   claim("6", "a", "b", BUYER), claim("7", "c", "b"))
        entities = nodes("a", "d") + nodes("b", kind="lot") + nodes("c", kind="buyer")
        snapshot = fixture(entities, valid + invalid)
        graph = Graph(snapshot)
        self.assertEqual(graph.provenance, {e.id: snapshot.provenance[e.id] for e in valid})
        self.assertEqual(graph.edges, {e.id: e for e in valid})
        self.check_incidence(graph, "a", 1, first, parallel)
        self.check_incidence(graph, "b", 2, *valid)
        self.check_incidence(graph, "c", 1, buyer)
        self.check_incidence(graph, "d", 0)

    def test_inclusive_cutoff_and_publication(self):
        active = replace(claim("1", "a", "b"), start=DAY, end=DAY, published=DAY)
        base = claim("2", "a", "c")
        for excluded in (replace(base, published=AFTER), replace(base, start=AFTER),
                         replace(base, end=BEFORE), replace(base, start=""),
                         replace(base, end="2000-02-30"), replace(base, published="")):
            with self.subTest(edge=excluded):
                graph = Graph(fixture(nodes("a") + nodes("b", "c", kind="lot"), (active, excluded)))
                self.assertEqual(graph.edges, {"1": active})
                self.check_incidence(graph, "a", 1, active)
                self.check_incidence(graph, "c", 0)

    def test_ambiguous_identity_and_alias_links(self):
        entities = nodes("a", "x") + nodes("b", "c", "d", kind="lot") + (Node("e", "lot", "d"),)
        kept = claim("1", "a", "b")
        edges = (kept, claim("2", "a", "d"), claim("3", "a", "e"),
                 claim("7", "x", "b"), claim("6", "a", "a"))
        for relation in ("alias", "same_as"):
            with self.subTest(relation=relation):
                alias = claim("4", "x", "c", relation)
                graph = Graph(fixture(entities, edges + (alias,)))
                self.assertEqual(graph.edges, {"1": kept})
                self.check_incidence(graph, "a", 1, kept)
                self.assertEqual(set(graph.nodes), {"a", "b"})
                future = replace(alias, published=AFTER)
                later = Graph(fixture(entities, edges + (future,)))
                self.assertEqual(later.edges, {"1": kept, "7": edges[3]})
                self.assertIn("c", later.nodes)

    def test_filing_is_evidence_only(self):
        entities = nodes("a") + nodes("b", kind="lot") + (Node("f", "filing", "f"),)
        kept = replace(claim("1", "a", "b"), reads=("f",))
        edges = (kept, claim("2", "a", "f"), claim("3", "f", "b"))
        graph = Graph(fixture(entities, edges))
        self.assertEqual(graph.edges, {"1": kept})
        self.check_incidence(graph, "a", 1, kept)
        self.check_incidence(graph, "b", 1, kept)

    def test_hub_limit_counts_distinct_suppliers(self):
        width = 64
        leaves = tuple(f"n{i}" for i in range(width))
        spokes = tuple(claim(key, key, "h") for key in leaves)
        extra = claim("parallel", leaves[1], "h")
        snapshot = fixture(nodes("h", kind="lot") + nodes(*leaves), spokes + (extra,))
        graph = Graph(snapshot, max_degree=width)
        self.check_incidence(graph, "h", width, *spokes, extra)
        self.check_incidence(graph, leaves[0], 1, spokes[0])
        self.check_incidence(graph, leaves[1], 1, spokes[1], extra)
        with self.assertRaises(ValueError):
            Graph(snapshot, max_degree=width - 1)
