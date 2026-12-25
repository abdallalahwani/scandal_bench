"""Counts derived from typed buckets, independent of the matcher."""
import unittest

from pilot.creator.validation.test_graph import nodes, claim, fixture, BUYER
from pilot.creator.validation.test_isolation import inert


def buckets(sizes):
    entities, edges = {}, []
    for i, (group, left, right) in enumerate(sizes):
        lot = f"L{i:04}"
        entities[lot], = nodes(lot, kind="lot")
        for kind, count in (("supplier", left), ("buyer", right)):
            for j in range(count):
                key = f"{kind}.{group}.{j}"
                entities[key], = nodes(key, kind=kind)
                rel = BUYER if kind == "buyer" else "framework_supplier_of"
                edges.append(claim(f"{lot}-{key}", key, lot, rel))
    return fixture(tuple(entities.values()), tuple(edges))


class Work(unittest.TestCase):
    def walk(self, sizes):
        from pilot.creator.graph import Graph
        from pilot.creator.motifs.kernel import Step, Pattern, matches
        pattern = Pattern("probe", ("supplier", "lot", "buyer"),
                          (Step("framework_supplier_of"), Step(BUYER, False)), "probe")
        graph = Graph(buckets(sizes))
        return sum(1 for _ in matches(graph, (pattern,))), graph.stats

    def test_proposal_boundary(self):
        with inert():
            base = [(i, 32, 32) for i in range(9)]
            for delta, rest in ((-1, [(9, 27, 29)]), (0, [(9, 28, 28)]),
                                (1, [(9, 28, 28), (10, 1, 1)])):
                with self.subTest(delta=delta):
                    count, work = self.walk(base + rest)
                    self.assertEqual(count, min(10000, 10000 + delta))
                    self.assertEqual(work["motif_joins"], count)
                    self.assertEqual(work["motif_paths"], 10000 + delta)
                    self.assertEqual(work["motif_skipped_proposal_limit"], max(delta, 0))
                    self.assertEqual(bool(work["motif_truncated"]), delta > 0)

    def test_join_boundary_including_duplicates(self):
        with inert():
            # 97 repeated anchors force high endpoint degree and suppress proposals.
            # These are joined then skipped, separately from the global cap. 97 * 1024 + 20 * 32 + (31..33) = 99999..100001.
            base = [(0, 32, 32)] * 97 + [(0, 20, 32)]
            for delta in (-1, 0, 1):
                with self.subTest(delta=delta):
                    count, work = self.walk(base + [(2, 1, 32 + delta)])
                    self.assertEqual(count, min(32, 32 + delta))
                    self.assertEqual(work["motif_joins"], min(100000, 100000 + delta))
                    self.assertEqual(work["motif_paths"], 100000 + delta)
                    self.assertEqual(work["motif_skipped_endpoint_hub"], 99968)
                    self.assertEqual(work["motif_skipped_join_limit"], max(delta, 0))
                    self.assertTrue(work["motif_truncated"])

    def test_no_cross_anchor_expansion(self):
        with inert():
            for width in (32, 64):
                count, work = self.walk([(0, width, 0), (1, 0, width)])
                self.assertEqual((count, work["motif_joins"]), (0, 0))
                self.assertEqual(work["motif_paths"], 0)
            count, work = self.walk([(0, 32, 33)])
            self.assertEqual((count, work["motif_joins"]), (0, 0))
            self.assertTrue(work["motif_truncated"])
            self.assertEqual(work["motif_skipped_hub"], 32 * 33)

    def test_independent_iteration_budget(self):
        """Python-line sentinel for disjoint buckets, independent of stats.

        The allowance scales linearly with input and permits 20 source lines
        per claim across two bucket passes. Native work remains unmeasured.
        """
        import sys
        from pilot.creator.graph import Graph
        from pilot.creator.motifs.kernel import Step, Pattern, matches

        def redundant(graph, rules):
            # Negative control. Stop excessive repeated scans before emission.
            for _ in range(32):
                for row in graph.edges.values():
                    if row is None:
                        raise AssertionError
            yield from matches(graph, rules)

        def bounded(walk, width):
            graph = Graph(buckets([(0, width, 0), (1, 0, width)]))
            pattern = Pattern("probe", ("supplier", "lot", "buyer"),
                              (Step("framework_supplier_of"), Step(BUYER, False)), "probe")
            remaining = 150 + 20 * len(graph.edges)
            def trace(frame, event, arg):
                nonlocal remaining
                if event == "line":
                    remaining -= 1
                    if remaining < 0:
                        raise AssertionError("iteration budget")
                return trace
            prior = sys.gettrace()
            try:
                sys.settrace(trace)
                self.assertEqual(list(walk(graph, (pattern,))), [])
            finally:
                sys.settrace(prior)

        with inert():
            for width in (32, 64):
                bounded(matches, width)
                with self.assertRaisesRegex(AssertionError, "iteration budget"):
                    bounded(redundant, width)
