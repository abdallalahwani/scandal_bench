"""Independent three-hop fixture. No labels, source files or application callbacks."""
from dataclasses import replace
from hashlib import sha256
import unittest

from pilot.creator.graph import Graph
from pilot.creator.schema import Edge, Node, Provenance, Role, Snapshot
from pilot.creator.validation.test_isolation import inert

DAY = "2020-05-01"
EARLY = "2020-01-01"
ROLE = "decision_role_at"
RULE = "review_policy_for"
ROLES = (
    Role("actor", "owns_shares_in", "parent"), Role("parent", "controls", "supplier"),
    Role("buyer", "contracted_with", "supplier"), Role("buyer", RULE, "supplier"),
    Role("actor", ROLE, "buyer"), Role("actor", "delegated_decision_at", "buyer"),
    Role("buyer", "independent_clearance_for", "actor"),
    Role("supplier", "framework_supplier_of", "lot"), Role("buyer", "framework_buyer_for", "lot"),
    Role("parent", ROLE, "buyer"),
)
FOCUS = ("a2", ROLE, "b2")


def link(key, a, role, b, start=EARLY):
    return Edge(key, a, role, b, start, "2020-06-30", start, ("read-" + key,))


def snapshot(rows):
    kinds = {"a": "actor", "b": "buyer", "s": "supplier", "p": "parent", "l": "lot"}
    ids = sorted({v for e in rows for v in (e.source, e.target)})
    pins = {e.id: Provenance(sha256(repr(e).encode()).hexdigest(), "/items/" + e.id)
            for e in rows}
    return Snapshot(tuple(Node(i, kinds[i[0]], i) for i in ids), tuple(rows), DAY, pins, ROLES)


def joined():
    rows = []
    for i in "0123":
        a, p, s, b = (prefix + i for prefix in "apsb")
        rows.extend((link("share"+i, a, "owns_shares_in", p),
                     link("own"+i, p, "controls", s),
                     link("contract"+i, b, "contracted_with", s, "2020-03-01"),
                     link("rule"+i, b, RULE, s)))
        if i != "2":
            rows.append(link("scope"+i, s, "framework_supplier_of", "l"+i))
    rows.extend(link("peer"+i, "a"+i, ROLE, "b"+i) for i in "45")
    return snapshot(rows)


def exposure(raw):
    """Tiny reference join over a single actor, independent of production methods."""
    def step(keys, role):
        return {e.target for e in raw.edges
                if e.source in keys and e.relation == role
                and e.start <= DAY <= e.end and e.published <= DAY}
    interests = step(step({"a2"}, "owns_shares_in"), "controls")
    buyers = step({"a2"}, ROLE)
    return interests & step(buyers, RULE) & step(buyers, "contracted_with")


class Indirect(unittest.TestCase):
    def test_structural_margin(self):
        with inert():
            from pilot.creator.motifs import enumerate_candidates
            from pilot.creator.controls import compare_pool
            graph = Graph(joined())
            pool = tuple(enumerate_candidates(graph))
            cases = [c for c in pool if c.motif == "indirect_interest"]
            self.assertEqual(len(cases), 4)
            rows = compare_pool(graph, cases)
            self.assertEqual(set(rows), {("a"+i, ROLE, "b"+i) for i in "0123"})
            for c in cases:
                self.assertFalse(set(graph.neighbors(c.source)) & set(graph.neighbors(c.target)))
                row = rows[c.source, ROLE, c.target]
                self.assertEqual((row["simple"], row["n"]), (0, 3))
                self.assertAlmostEqual(row["score"], 1/4 if c.source == "a2" else 1/6)
            self.assertAlmostEqual(rows[FOCUS]["baseline"], 1/6)
            self.assertAlmostEqual(rows[FOCUS]["matched"], 1/12)

    def test_virtual_increment_and_replay(self):
        with inert():
            from pilot.creator.discovery import discover
            from pilot.creator.motifs import assess, enumerate_candidates
            raw = joined()
            original = repr(raw)
            g = Graph(raw)
            c, = [c for c in enumerate_candidates(g)
                  if (c.source, c.relation, c.target) == FOCUS]
            self.assertEqual(c.path, ("share2", "own2", "contract2"))
            self.assertEqual(exposure(raw), set())
            virtual = link("virtual", *FOCUS, DAY)
            augmented = snapshot([*raw.edges, virtual])
            self.assertEqual(exposure(augmented), {"s2"})
            wrong = snapshot([e for e in augmented.edges if e.id != "peer4"])
            self.assertEqual(exposure(wrong), {"s2"})
            restored = snapshot([e for e in augmented.edges if e != virtual])
            self.assertEqual(restored, raw)
            self.assertEqual(exposure(restored), set())
            review = assess(g, c)
            self.assertFalse(review["missing"])
            self.assertEqual(set(review["after"]) - set(review["before"]), {"review_indirect_interest"})
            self.assertEqual(review["before"], review["removed"])
            self.assertEqual(set(review["peer_ids"]), {"peer4", "peer5"})
            self.assertEqual(review["reachability"], {
                "before": {"count": 0, "paths": ()},
                "after": {"count": 1, "paths": (("@virtual", "contract2"),)},
                "removed": {"count": 0, "paths": ()}})
            self.assertFalse(g.observed("a2", "b2"))
            report = discover(raw)
            self.assertFalse(report["truncated"])
            row, = report["ranked"]
            self.assertEqual(row["depth"], 3)
            self.assertEqual(tuple(row["candidate"][k] for k in ("source", "relation", "target")), FOCUS)
            self.assertEqual(row["reads"], 6)
            self.assertEqual(row["explanation"]["reachability_delta"],
                             {"delta": 1, "new_contract_ids": ["contract2"], "restored": True})
            self.assertEqual(report, discover(replace(raw, nodes=raw.nodes[::-1], edges=raw.edges[::-1])))
            self.assertEqual(repr(raw), original)
            self.assertEqual(exposure(raw), set())

    def test_vetoes(self):
        with inert():
            from pilot.creator.discovery import discover
            raw = joined()
            def edit(key, **fields):
                return snapshot([replace(e, **fields) if e.id == key else e for e in raw.edges])
            def plus(*edges):
                return snapshot(raw.edges + edges)
            for reason, variant in (
                ("expired", edit("own2", end="2020-04-30")),
                ("future", edit("share2", published="2020-05-02")),
                ("policy timing", edit("rule2", start=DAY)),
                ("alternate buyer", plus(link("delegated", "a2", "delegated_decision_at", "b8"),
                                         link("second", "b8", "contracted_with", "s2"))),
                ("parallel", plus(link("copy", "a2", "owns_shares_in", "p2"))),
                ("shared pin", replace(raw, provenance={**raw.provenance, "rule2":
                     replace(raw.provenance["rule2"], sha256=raw.provenance["own2"].sha256)})),
                ("reverse", edit("contract2", source="s2", target="b2")),
                ("policy", snapshot([e for e in raw.edges if e.id != "rule2"])),
                ("shared read", edit("rule2", reads=("read-share2",))),
                ("equivalent", plus(link("other", "a2", "delegated_decision_at", "b2"))),
                ("mitigated", plus(link("clear", "b2", "independent_clearance_for", "a2"))),
                ("alias", replace(raw, nodes=raw.nodes+(Node("a6", "actor", "a2"),))),
                ("peer", snapshot([e for e in raw.edges if e.id != "peer4"])),
                ("hub", plus(*(link(f"edge{j}", "s2", "framework_supplier_of", f"lx{j}")
                               for j in range(63))))):
                with self.subTest(reason=reason):
                    report = discover(variant)
                    self.assertEqual(report["ranked"], [])
                    if reason in ("shared read", "shared pin", "policy timing"):
                        key = ("no_prior_interest_or_policy" if reason == "policy timing"
                               else "dependent_evidence")
                        self.assertEqual(report["vetoes"][key], 1)
                        self.assertEqual(report["contrasts"]["increment"], 3)
                    if reason == "hub":
                        self.assertTrue(report["truncated"])
            limited = discover(raw, limit=3)
            self.assertTrue(limited["truncated"])
            self.assertFalse(limited["ranked"])

    def test_masked_joined_layers(self):
        with inert():
            from pilot.creator.controls import compare_pool
            from pilot.creator.evaluation import blind
            from pilot.creator.motifs import enumerate_candidates
            # Only one eligible observed role. Other opportunities remain unknown.
            raw = joined()
            visible = [e for e in raw.edges if e.relation != ROLE]
            blinded = snapshot(visible + [link("trial_fact", *FOCUS, DAY)])
            def inspect(masked):
                self.assertEqual(set(masked.edges), set(visible))
                self.assertEqual(masked.provenance, snapshot(visible).provenance)
                self.assertTrue(all(e.relation != ROLE for e in masked.edges))
                return Graph(masked)
            result = blind(blinded, inspect, enumerate_candidates, compare_pool, frozenset({ROLE}))
            from pilot.creator.validation.audit import comparison_available
            self.assertTrue(comparison_available(result))
            self.assertEqual(result["status"], "complete")
            all_scores = result["overall"]
            self.assertEqual((all_scores["total_candidates"], all_scores["recovered"]), (4, 1))
            self.assertEqual(result["matched"][0]["competitors"], 3)
            for method, worst in (("hub", 4), ("simple", 4), ("graph", 1), ("matched", 1)):
                rank = all_scores["methods"][method]["ranks"][0]
                self.assertEqual((rank["best"], rank["worst"]), (1, worst))

            # Same visible graph, different withheld truth. A high graph score
            # cannot establish that the role exists, or even identify it reliably.
            placebo = snapshot(visible + [link("trial_fact", "a0", ROLE, "b0", DAY)])
            other = blind(placebo, inspect, enumerate_candidates, compare_pool, frozenset({ROLE}))
            self.assertEqual(result["audit"]["pool_sha256"], other["audit"]["pool_sha256"])
            rank = other["overall"]["methods"]["graph"]["ranks"][0]
            self.assertEqual((rank["best"], rank["worst"]), (2, 4))

    def test_framework_shorter_and_shared(self):
        with inert():
            from pilot.creator.discovery import discover
            # One independent controller source and one notice reused across
            # membership, buyer and contract observations. Two lot witnesses.
            edges = [link("owner", "p", "controls", "s")]
            notice = [link("signed", "b", "contracted_with", "s")]
            for lot in ("l1", "l2"):
                notice.extend((link(lot+"x", "s", "framework_supplier_of", lot),
                               link(lot+"y", "b", "framework_buyer_for", lot)))
            raw = snapshot(edges + [replace(e, reads=("notice",)) for e in notice])
            pins = dict(raw.provenance)
            for e in notice:
                pins[e.id] = replace(pins[e.id], sha256=sha256(b"notice").hexdigest())
            report = discover(replace(raw, provenance=pins))
            self.assertEqual(report["ranked"], [])
            self.assertEqual(report["counts"]["source_units"], 2)
            self.assertEqual(report["motifs"]["framework_control"], 2)
            self.assertEqual(report["counts"]["triples"], 1)
            self.assertEqual(report["work"]["shorter_connections"], 2)
            self.assertEqual(report["vetoes"]["decision_capacity"], 2)
            self.assertEqual(report["vetoes"]["dependent_framework_roles"], 2)
            self.assertEqual(report["vetoes"]["shorter_contract_path"], 2)
            self.assertEqual(report["distinct_reads"], {"2": 2})
