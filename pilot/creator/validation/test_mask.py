"""Blind software control on invented relations. Truth never enters the scorer."""
from dataclasses import replace
import unittest

from pilot.creator.validation.test_graph import fixture
from pilot.creator.schema import Candidate, Edge, Node, Role
from pilot.creator.validation.test_isolation import inert


ROLE = "subcontract_to"
MEMBER = "framework_supplier_of"


def edge(k, a, b, relation=MEMBER):
    return Edge(k, a, relation, b, "2000-02-28", "2000-03-01", "2000-02-28", ("u-" + k,))


def sample():
    nodes = tuple(Node(i, "supplier" if i in "abcd" else "lot", i) for i in "abcdxyz")
    raw = fixture(nodes, (
        edge("h", "a", "b", ROLE), edge("p", "a", "b", ROLE), edge("r", "b", "a", ROLE),
        replace(edge("s", "a", "z"), reads=("u-r", "cross")),
        replace(edge("t", "d", "z"), reads=("cross",)),
        edge("1", "a", "x"), edge("2", "b", "x"),
        edge("3", "c", "y"), edge("4", "d", "y")))
    return replace(raw, roles=raw.roles + (Role("supplier", ROLE, "supplier"),))


def opportunities(graph):
    # Synthetic control only. Each retained lot has exactly two participants.
    for lot in graph.nodes.values():
        if lot.kind == "lot":
            a, b = graph.incident(lot.id)
            yield Candidate(a.source, ROLE, b.source, (a.id, b.id), (), "framework_overlap")
            yield Candidate(b.source, ROLE, a.source, (b.id, a.id), (), "framework_overlap")


class Mask(unittest.TestCase):
    def test_pre_feature_mask_and_replay(self):
        with inert():
            from pilot.creator.graph import Graph
            from pilot.creator.controls import compare_pool
            from pilot.creator.evaluation.holdout import blind
            snap = sample()
            self.assertEqual(len(Graph(snap).edges), 9)
            seen = []

            def inspect(raw):
                self.assertEqual({e.id for e in raw.edges}, set("1234"))
                self.assertEqual({n.id for n in raw.nodes}, set("abcdxy"))
                self.assertEqual(set(raw.provenance), set("1234"))
                for e in raw.edges:
                    self.assertTrue({"u-h", "u-p", "u-r"}.isdisjoint(e.reads))
                graph = Graph(raw)
                self.assertFalse(graph.observed("a", "b"))
                self.assertEqual(graph.degree("a"), 1)
                seen.append(True)
                return graph

            def run(raw, **kwargs):
                return blind(raw, inspect, opportunities, compare_pool, frozenset({ROLE}), **kwargs)

            out = run(snap)
            self.assertEqual(seen, [True])
            self.assertEqual(out["status"], "complete")
            self.assertEqual(out["overall"]["recovered"], 1)
            self.assertEqual(out["overall"]["total_candidates"], 4)
            self.assertEqual(out["matched"][0]["competitors"], 2)
            self.assertEqual(out["matched"][0]["ranks"]["methods"]["hub"]["ranks"][0]["worst"], 3)
            self.assertEqual(out, run(replace(snap, edges=snap.edges[::-1], nodes=snap.nodes[::-1])))
            limited = run(snap, limit=1)
            self.assertEqual(limited["status"], "truncated")
            self.assertNotIn("overall", limited)

    def test_shared_unit_collapse(self):
        with inert():
            from pilot.creator.graph import Graph
            from pilot.creator.controls import compare_pool
            from pilot.creator.evaluation.holdout import blind
            snap = sample()
            shared = tuple(replace(e, reads=("one",)) for e in snap.edges)
            out = blind(replace(snap, edges=shared), Graph, opportunities, compare_pool,
                        frozenset({ROLE}))
            self.assertEqual(out["audit"]["retained_rows"], 0)
            self.assertEqual(out["status"], "infeasible_shared_source")
            self.assertNotIn("overall", out)
