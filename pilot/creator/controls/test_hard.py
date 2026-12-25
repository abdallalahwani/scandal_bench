"""Small synthetic opportunity pools. All identifiers are canonical."""

from types import SimpleNamespace
import unittest

from . import compare_pool


DAY = "2001-01-15"


def candidate(source, target):
    return SimpleNamespace(source=source, relation="subcontract_to", target=target,
                           path=(), evidence=(), motif="test")


def key(item):
    return item.source, item.relation, item.target


def graph(*pairs):
    nodes = {}
    edges = {}
    for i, (source, target) in enumerate(pairs):
        for name in (source, target):
            kind = "lot" if name in "XYZ" else "supplier"
            nodes[name] = SimpleNamespace(id=name, kind=kind, canonical=name)
        eid = f"e{i}"
        edges[eid] = SimpleNamespace(
            id=eid, source=source, relation="framework_supplier_of", target=target,
            start="2001-01-01", end=DAY, published=DAY, reads=(f"r{i}",),
        )
    return SimpleNamespace(nodes=nodes, edges=edges, cutoff=DAY,
                           stats={}, blocked_pairs=frozenset())


# Both endpoint degree vectors are (1, 1). Only the first pair has a witness.
PAIRS = (("A", "X"), ("B", "X"), ("C", "Y"), ("D", "Z"))


class HardControls(unittest.TestCase):
    def setUp(self):
        self.pool = (candidate("A", "B"), candidate("C", "D"))
        self.ab, self.cd = map(key, self.pool)

    def test_shared_lot_and_disconnected_peer(self):
        result = compare_pool(graph(*PAIRS), self.pool)
        self.assertEqual(set(result), {self.ab, self.cd})
        for pair, count, score, baseline in (
            (self.ab, 1, 0.5, 0.0), (self.cd, 0, 0.0, 0.5)
        ):
            with self.subTest(pair=pair):
                row = result[pair]
                self.assertEqual(row["simple"], count)
                self.assertEqual(row["score"], score)
                self.assertIs(row["supported"], True)
                self.assertEqual(row["n"], 1)
                self.assertEqual(row["baseline"], baseline)

    def test_no_invented_peer(self):
        result = compare_pool(graph(*PAIRS), self.pool[:1])
        self.assertEqual(set(result), {self.ab})
        row = result[self.ab]
        self.assertIs(row["supported"], False)
        self.assertEqual((row["n"], row["baseline"]), (0, 0.0))
        self.assertIsNone(row["matched"])
        self.assertIsNone(row["ranks"]["matched"])
        self.assertEqual(row["reason"], "no_exact_peer")

    def test_equal_degree_sum_does_not_match_reversed_vector(self):
        data = graph(*PAIRS, ("A", "Y"), ("D", "X"))
        result = compare_pool(data, self.pool)
        for pair in (self.ab, self.cd):
            self.assertIs(result[pair]["supported"], False)
            self.assertEqual(result[pair]["n"], 0)

    def test_exact_degrees_require_matching_roles(self):
        # Preserve both (1, 1) vectors and change just one supplier role.
        for endpoint in ("C", "D"):
            with self.subTest(endpoint=endpoint):
                data = graph(*PAIRS)
                edge = next(e for e in data.edges.values() if e.source == endpoint)
                edge.relation = "awarded"
                result = compare_pool(data, self.pool)
                for pair in (self.ab, self.cd):
                    self.assertIs(result[pair]["supported"], False)
                    self.assertEqual(result[pair]["n"], 0)
                    self.assertIsNone(result[pair]["matched"])

    def test_shared_hub_tie(self):
        data = graph(("A", "X"), ("B", "X"), ("C", "X"), ("D", "X"))
        result = compare_pool(data, self.pool)
        self.assertEqual(set(result), {self.ab, self.cd})
        for row in result.values():
            self.assertEqual(row["simple"], 1)
            self.assertEqual(row["score"], 0.25)
            self.assertEqual(row["baseline"], 0.25)
            self.assertEqual(row["n"], 1)
            for method in ("simple", "score", "hub", "matched"):
                self.assertEqual(row["ranks"][method], [1, 2])
        self.assertEqual(result[self.ab]["hub"], result[self.cd]["hub"])

    def test_parallel_disclosures_do_not_change_any_control(self):
        expected = compare_pool(graph(*PAIRS), self.pool)
        repeated = graph(*PAIRS, ("A", "X"), ("B", "X"), ("C", "Y"))
        self.assertEqual(compare_pool(repeated, self.pool), expected)

    def test_cutoff_is_inclusive(self):
        data = graph(*PAIRS)
        data.edges["e1"].start = DAY
        self.assertEqual(compare_pool(data, self.pool)[self.ab]["score"], 0.5)

    def test_late_publication_rejected_before_scoring(self):
        data = graph(*PAIRS)
        data.edges["e0"].published = "2001-01-16"
        with self.assertRaises(ValueError):
            compare_pool(data, self.pool)

    def test_seeded_order_invariance(self):
        expected = compare_pool(graph(*PAIRS), self.pool, seed=19)
        data = graph(*PAIRS)
        data.edges = dict(reversed(data.edges.items()))
        data.nodes = dict(reversed(data.nodes.items()))
        actual = compare_pool(data, self.pool[::-1], seed=19)
        for pair in (self.ab, self.cd):
            self.assertIs(type(actual[pair]["random"]), int)
        self.assertEqual(actual, expected)

    def test_seed_bounds(self):
        for seed in (-1, True, 2**64):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                compare_pool(graph(*PAIRS), self.pool, seed=seed)
