"""Hand-calculated read and exclusion controls, synthetic data only."""
from dataclasses import replace
import unittest

from pilot.creator.graph import Graph
from pilot.creator.schema import Candidate
from pilot.creator.validation.test_isolation import inert
from pilot.creator.validation.test_mask import sample


def subset(raw, edges):
    return replace(raw, edges=tuple(edges),
                   provenance={e.id: raw.provenance[e.id] for e in edges})


class Evidence(unittest.TestCase):
    def test_open_requires_evidence(self):
        with inert():
            raw = sample()
            fact = replace(raw.edges[0], end=None)
            one = subset(raw, [fact])
            pin = replace(one.provenance[fact.id], open_evidence="/period/open")
            good = replace(one, provenance={fact.id: pin})
            self.assertEqual(Graph(good).edges, {fact.id: fact})
            for pins in ({}, one.provenance, {fact.id: replace(pin, locator=" ")},
                         {fact.id: replace(pin, sha256="Z"*64)}, {**good.provenance, "orphan": pin}):
                with self.subTest(pins=pins), self.assertRaises(ValueError):
                    Graph(replace(one, provenance=pins))

    def test_history_and_exact_removal(self):
        with inert():
            raw = sample()
            first, parallel, reverse = raw.edges[:3]
            base = raw.edges[-4:]
            clean = Graph(subset(raw, base))
            for e in (first, parallel, reverse, replace(reverse, end="2000-02-28")):
                g = Graph(subset(raw, base + (e,)))
                self.assertTrue(g.observed("a", "b"))
                self.assertTrue(g.observed("b", "a"))
            future = Graph(subset(raw, base + (replace(reverse, published="2000-03-01"),)))
            self.assertFalse(future.observed("a", "b"))
            self.assertEqual(future.edges, clean.edges)
            self.assertEqual(future.provenance, clean.provenance)
            self.assertEqual(Graph(raw).degree("b"), 2)
            remaining = list(raw.edges)
            for e in raw.edges[:-4]:
                remaining.remove(e)
                g = Graph(subset(raw, remaining))
                self.assertEqual(g.observed("a", "b"), reverse in remaining)
            self.assertEqual(g.edges, clean.edges)
            self.assertEqual(g.provenance, clean.provenance)
            self.assertEqual(g.blocked_pairs, clean.blocked_pairs)
            for k in clean.nodes:
                self.assertEqual(g.neighbors(k), clean.neighbors(k))
                self.assertEqual(g.incident(k), clean.incident(k))

    def test_distinct_read_union(self):
        with inert():
            from pilot.creator.discovery import screen
            raw = sample()
            left, right, *other = raw.edges[-4:]
            c = Candidate("a", "subcontract_to", "b", ("1", "2"), (), "framework_overlap")
            for count in (1, 12, 13):
                e = replace(left, reads=(right.reads[0],) + tuple(map(str, range(count-1))))
                g = Graph(subset(raw, [e, right, *other]))
                self.assertEqual(screen(g, c), (None if count <= 12 else "read_budget", count))
                self.assertEqual(screen(g, replace(c, evidence=("4",)))[0], "unrelated_evidence")
                self.assertEqual(screen(g, replace(c, path=("1", "1")))[0], "invalid_evidence")
