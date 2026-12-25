"""Software fixtures only. No data imports, disk reads, searches or outcomes."""
from types import SimpleNamespace as Row
from unittest import TestCase
from unittest.mock import patch

from . import ControlLimit, RULES, compare, compare_pool, scores
from .test_hard import DAY, PAIRS, candidate, graph, key


def add(g, a, role, b):
    i = str(len(g.edges))
    for name, kind in (a, b):
        g.nodes[name] = Row(id=name, canonical=name, kind=kind)
    g.edges[i] = Row(id=i, source=a[0], target=b[0], relation=role,
                     start=DAY, end=DAY, published=DAY, reads=(i,))
    return g.edges[i]


def indirect(g, i, *, extra=False):
    a, p = ("a"+str(i), "actor"), ("p"+str(i), "parent")
    s, b = ("s"+str(i), "supplier"), ("b"+str(i), "buyer")
    add(g, a, "owns_shares_in", p)
    add(g, p, "controls", s)
    add(g, b, "contracted_with", s)
    if extra:
        add(g, ("other"+str(i), "buyer"), "contracted_with", s)
    return Row(source=a[0], relation="decision_role_at", target=b[0])


class Comparisons(TestCase):
    def test_indirect_positive_and_three_matched_hubs(self):
        g = graph()
        pool = [indirect(g, i, extra=i != 0) for i in range(4)]
        rows = compare_pool(g, iter(pool))
        for i, item in enumerate(pool):
            r = rows[key(item)]
            self.assertEqual((r["simple"], r["hub"], r["n"]), (0, 2, 3))
            self.assertEqual((r["typed_two"], r["typed_three"]), (0, 1))
            self.assertEqual(r["score_three"], r["score"])
            self.assertAlmostEqual(r["score"], 1/6 if i else 1/4)
            self.assertEqual(r["ranks"]["simple"], [1, 4])
            self.assertEqual(r["ranks"]["score"], [2, 4] if i else [1, 1])
            self.assertEqual(compare(g, item, pool=pool), r)
        self.assertAlmostEqual(rows[key(pool[0])]["matched"], 1/12)
        self.assertEqual(compare_pool(g, pool[::-1]), rows)

    def test_framework_shorter_route_is_visible(self):
        g = graph()
        p, s = ("p", "parent"), ("s", "supplier")
        x, b = ("x", "lot"), ("b", "buyer")
        add(g, p, "controls", s)
        add(g, s, "framework_supplier_of", x)
        add(g, b, "framework_buyer_for", x)
        add(g, b, "contracted_with", s)
        item = Row(source="p", relation="decision_role_at", target="b")
        r = compare(g, item)
        self.assertEqual((r["simple"], r["typed_two"], r["typed_three"]), (1, 0, 1))
        self.assertAlmostEqual(r["score"], 1/6)
        self.assertIsNone(r["matched"])

    def test_masked_membership_completion(self):
        g = graph(("A", "X"), ("B", "X"), ("B", "Y"))
        item = Row(source="A", relation="framework_supplier_of", target="Y")
        r = compare(g, item)
        self.assertEqual((r["simple"], r["typed_three"], r["score"]), (0, 1, 0.25))
        g.degree = lambda _: 999
        item.path = ("hidden",)
        self.assertEqual(compare(g, item), r)

    def test_identical_feature_hard_negative(self):
        g = graph()
        pair = [indirect(g, i) for i in range(2)]
        # Only the test knows which synthetic label is held out.
        rows = scores(g, pair)
        for name in ("graph", "simple", "hub", "matched"):
            self.assertEqual(rows[key(pair[0])][name], rows[key(pair[1])][name])
        self.assertEqual(rows[key(pair[0])]["matched"], 0.0)
        self.assertIsNone(scores(g, pair[:1])[key(pair[0])]["matched"])

    def test_wrong_role_direction_and_time(self):
        for change in ("reverse", "role", "later", "expired", "alias"):
            g = graph()
            item = indirect(g, 0)
            e = g.edges["1"]
            if change == "reverse":
                e.source, e.target = e.target, e.source
            elif change == "role":
                e.relation = "directs"
            elif change == "later":
                e.published = "2002-01-01"
            elif change == "expired":
                e.end = "2001-01-14"
            else:
                g.nodes["s0"].canonical = "p0"
            if change in {"role", "reverse"}:
                self.assertEqual(compare(g, item)["score"], 0)
            else:
                with self.assertRaises(ValueError):
                    compare(g, item)

    def test_shared_intermediates_and_duplicates(self):
        g = graph()
        item = indirect(g, 0)
        add(g, ("a0", "actor"), "owns_shares_in", ("q", "parent"))
        add(g, ("q", "parent"), "controls", ("s0", "supplier"))
        add(g, ("q", "parent"), "controls", ("s0", "supplier"))
        row = compare(g, item, rules=RULES*2)
        self.assertEqual(row["typed_three"], 2)
        self.assertAlmostEqual(row["score"], 1/3)

    def test_competition_union(self):
        g = graph()
        a, b, x = ("A", "supplier"), ("B", "supplier"), ("X", "lot")
        add(g, a, "awarded", x)
        add(g, b, "unsuccessful", x)
        add(g, ("C", "buyer"), "framework_buyer_for", x)
        self.assertAlmostEqual(compare(g, candidate("A", "B"))["score"], 1/3)
        self.assertEqual(compare(g, candidate("B", "A"))["score"], 0)
        for endpoint in (a, b):
            add(g, endpoint, "framework_supplier_of", x)
        self.assertEqual(compare(g, candidate("A", "B"))["typed_two"], 1)

    def test_reverse_peer_weighting(self):
        g = graph()
        pool = []
        for i in range(2):
            a, b = ("a"+str(i), "supplier"), ("b"+str(i), "supplier")
            x = ("x"+str(i), "lot")
            add(g, a, "awarded", x)
            add(g, b, "unsuccessful", x)
            add(g, b, "awarded", ("y"+str(i), "lot"))
            add(g, a, "unsuccessful", ("z"+str(i), "lot"))
            pool.extend([candidate(a[0], b[0]), candidate(b[0], a[0])])
        rows = compare_pool(g, pool)
        self.assertEqual(rows, compare_pool(g, pool[::-1]))
        for r in rows.values():
            self.assertEqual((r["n"], r["baseline"]), (1, 0.25))
        for r in compare_pool(g, pool[:2]).values():
            self.assertEqual(r["n"], 0)
            self.assertIsNone(r["ranks"]["matched"])

    def test_collision_and_order(self):
        g = graph(*PAIRS)
        pool = [candidate("A","B"), candidate("C","D")]
        with patch(__package__+".priority", return_value=1):
            for row in compare_pool(g, pool).values():
                self.assertEqual(row["ranks"]["random"], [1, 2])

    def test_deny_partial_duplicate_and_direct_evidence(self):
        g = graph(*PAIRS)
        ab = candidate("A","B")
        with self.assertRaises(ValueError):
            compare_pool(g, [ab, ab])
        with self.assertRaises(ValueError):
            compare(g, ab, pool=[])
        g.stats["motif_truncated"] = 1
        with self.assertRaises(ControlLimit):
            scores(g, [ab])
        g.stats.clear()
        g.blocked_pairs = {("A","B")}
        with self.assertRaises(ValueError):
            compare_pool(g, [ab])
        g.blocked_pairs = set()
        add(g, ("B","supplier"), "subcontract_to", ("A","supplier"))
        with self.assertRaises(ValueError):
            compare_pool(g, [ab])

    def test_invalid_templates_and_open_ends(self):
        g = graph(*PAIRS)
        ab = candidate("A", "B")
        for rule in (None, (), (("a", "b", "c"), ((), ()))):
            with self.assertRaises(ValueError):
                compare(g, ab, rules=(rule,))
        item = indirect(g, 0)
        edge = list(g.edges.values())[-1]
        edge.end = None
        with self.assertRaises(ValueError):
            compare(g, item)
        g.provenance = {edge.id: Row(open_evidence="/scope/open")}
        self.assertEqual(compare(g, item)["score"], 0.25)

    def test_caps(self):
        g = graph()
        for i in range(10001):
            name = str(i)
            g.nodes[name] = Row(id=name, canonical=name, kind="supplier")
        pool = [candidate("0", str(i)) for i in range(1, 10001)]
        for i in range(10):
            add(g, ("0","supplier"), "framework_supplier_of", ("lot"+str(i),"lot"))
        rows = compare_pool(g, iter(pool))
        self.assertEqual(sum(r["probes"] for r in rows.values()), 100000)
        with self.assertRaises(ControlLimit) as cm:
            compare_pool(g, iter(pool + [pool[0]]))
        self.assertEqual(cm.exception.examined, 10001)
        add(g, ("9999","supplier"), "framework_supplier_of", ("extra","lot"))
        with self.assertRaises(ControlLimit) as cm:
            compare_pool(g, pool)
        self.assertEqual(cm.exception.skipped, 1)
        self.assertEqual(cm.exception.probes, 99991)
