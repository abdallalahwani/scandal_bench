"""Only generated tokens. No data loader, network, model or historical sources."""
from dataclasses import replace
from hashlib import sha256
import unittest

from .discovery import discover, packed, screen, vetoes, withholding
from .fixtures import blinded, indirect
from .graph import Graph
from .schema import Edge, Node, Provenance, Snapshot, Candidate, Role


def change(s, key, **attrs):
    return replace(s, edges=tuple(replace(e, **attrs) if e.id == key else e for e in s.edges))


def append(s, *edges):
    pins = {e.id: Provenance(sha256(e.id.encode()).hexdigest(), "/"+e.id) for e in edges}
    return replace(s, edges=s.edges+edges, provenance={**s.provenance, **pins})


def edge(key, a, rel, b):
    return Edge(key, a, rel, b, "2000-01-01", "2002-01-01", "2000-01-01", (key,))


class Guards(unittest.TestCase):
    def test_screen(self):
        c = Candidate("a0", "decision_role_at", "b0", ("a0","p0","b0"),
                      ("scopeb0",), "indirect_interest")
        s = indirect()
        self.assertEqual(screen(Graph(s), c), (None, 4))
        for edits in (dict(source="b0"), dict(path=("p0","a0","b0")),
                      dict(path=("a0","p0","a0")), dict(evidence=("scopeb2",))):
            self.assertIsNotNone(screen(Graph(s), replace(c, **edits))[0])
        old = edge("old", "b0", "independent_clearance_for", "a0")
        self.assertEqual(screen(Graph(append(s, replace(old, end="2001-01-01"))), c)[0],
                         "observed_dyad")
        self.assertEqual(screen(Graph(append(s, replace(old, published="2002-01-01"))), c),
                         (None, 4))

    def test_veto(self):
        ev = dict(change=1, quality=1, reasons=[])
        context = dict(before=[], after=["q"], removed=[], alternative="a",
                       discriminators=["d"], missing=[])
        ctrl = dict(score=1, baseline=0, n=3, supported=True)
        for updates in (dict(n=0), dict(score=0), dict(supported=False)):
            self.assertTrue(vetoes(ctrl | updates, ev, context, 4))
        self.assertTrue(vetoes(ctrl, ev, context | dict(after=[]), 4))
        with self.assertRaises(ValueError):
            vetoes(ctrl | dict(score=float("nan")), ev, context, 4)


class Integrated(unittest.TestCase):
    def test_indirect_and_replay(self):
        s = indirect()
        first = discover(s, limit=4)
        self.assertFalse(first["truncated"])
        self.assertEqual(first["reachability"], dict(before=0, after=4, removed=0))
        self.assertEqual(first["comparisons"]["simple"]["max"], 0)
        self.assertEqual(first["counts"]["eligible"], 1)
        row, = first["ranked"]
        self.assertEqual((row["candidate"]["source"],row["depth"],row["reads"]), ("a0",3,6))
        self.assertEqual(row["explanation"]["controls"]["n"], 3)
        self.assertEqual(packed(first), packed(discover(replace(
            s, edges=s.edges[::-1], nodes=s.nodes[::-1]), limit=4)))
        capped = discover(s, limit=3)
        self.assertTrue(capped["truncated"])
        self.assertEqual(capped["work"]["witness_truncated"], 1)
        self.assertFalse(capped["ranked"])

    def test_degree_baselines_and_order(self):
        from random import Random
        rng = Random(617)
        for _ in range(6):
            order = rng.sample(range(4), 4)
            r = discover(indirect(placement=order))
            self.assertEqual(r["ranked"][0]["candidate"]["source"], "a"+str(order[0]))
            for baseline in r["intermediate_baselines"].values():
                self.assertEqual(baseline["minimum_degree_ties"], 2)
        null = discover(indirect(equal=True))
        self.assertEqual(null["comparisons"]["score"]["unique"], 1)
        self.assertFalse(null["ranked"])

    def test_peer_cap_and_signatures(self):
        s = indirect()
        roles = tuple(r for r in Graph(s).roles if r.source_kind != "actor"
                      or r.relation != "decision_role_at")
        c = Candidate("a0", "decision_role_at", "b0", ("a0","p0","b0"),
                      ("scopeb0",), "indirect_interest")
        for vocab in (roles, roles+(Role("buyer","decision_role_at","actor"),)):
            omitted = replace(s, roles=vocab)
            self.assertEqual(screen(Graph(omitted), c)[0], "undeclared_proposal")
            result = discover(omitted)
            self.assertEqual(result["work"]["motif_skipped_undeclared_role"],4)
            self.assertFalse(result["ranked"])
        nodes = tuple(Node(f"{p}{i}",kind,f"{p}{i}") for i in range(255)
                      for p,kind in (("j","actor"),("k","buyer")))
        extra = [edge(f"obs{i}",f"j{i}","decision_role_at",f"k{i}") for i in range(255)]
        for count in (254,255):
            snap = append(replace(s,nodes=s.nodes+nodes),*extra[:count])
            r = discover(snap)
            self.assertEqual(r["truncated"], count==255)
            self.assertEqual(bool(r["ranked"]), count==254)

    def test_support_removed(self):
        s = indirect()
        for changed in (change(s,"a0",end="2001-01-02"), change(s,"scopeb0",published="2002-01-01"),
                        change(s,"scopeb0",reads=("b0",)), change(s,"x0",reads=("x1",)),
                        append(s,edge("del","a0","delegated_decision_at","b0")),
                        append(s,edge("cl","b0","independent_clearance_for","a0")),
                        replace(s,nodes=s.nodes+(Node("alias","actor","a0"),))):
            self.assertFalse(discover(changed)["ranked"])
        for n in (12,13):
            result = discover(change(s,"x0",reads=tuple(f"u{i}" for i in range(n-5))))
            self.assertEqual(bool(result["ranked"]), n == 12)

    def test_symmetric_overlap_and_hub(self):
        s = blinded(complete=True)
        r = discover(s)
        self.assertEqual(r["work"]["motif_paths"],16)
        self.assertEqual(r["counts"]["triples"],8)
        self.assertFalse(r["ranked"])
        nodes = (Node("l","lot","l"),) + tuple(Node(str(i),"supplier",str(i)) for i in range(65))
        hub = append(Snapshot(nodes,(),s.cutoff), *(
            edge(n.id,n.id,"framework_supplier_of","l") for n in nodes[1:]))
        r = discover(hub)
        self.assertTrue(r["truncated"])
        self.assertEqual(r["work"]["motif_skipped_hub"],65*64)
        self.assertFalse(r["ranked"])

    def test_framework_shortcut(self):
        s = indirect()
        s = append(replace(s,nodes=s.nodes+(Node("L","lot","L"),)),
                   edge("m","s0","framework_supplier_of","L"),
                   replace(edge("n","b0","framework_buyer_for","L"), reads=("m",)))
        r = discover(s)
        self.assertGreaterEqual(r["work"]["shorter_connections"],1)
        self.assertIn("shorter_contract_path", r["vetoes"])
        self.assertIn("dependent_framework_roles", r["vetoes"])
        self.assertFalse(any(row["candidate"]["motif"] == "framework_control" for row in r["ranked"]))

    def test_blinded(self):
        s = blinded(complete=True)
        rel = "framework_supplier_of"
        for sample in (s, blinded()):
            r = withholding(sample, rel)
            self.assertEqual(r["status"],"complete")
            self.assertEqual(r["overall"]["total_withheld"],1)
        self.assertEqual(withholding(s,rel)["overall"]["recovered"],1)
        same = replace(s,edges=tuple(replace(e, reads=("unit",)) for e in s.edges))
        self.assertEqual(withholding(same,rel)["status"],"infeasible_shared_source")

    def test_independent_premises_and_cost(self):
        s = indirect()
        primary = discover(s)["ranked"][0]["rank_terms"]
        self.assertEqual((primary["independent_premise_documents"], primary["useful_steps"],
                          primary["new_contracts"], primary["reads"]), (4, 3, 1, 6))
        more = discover(change(s, "scopeb0", reads=("scopeb0", "second")))["ranked"][0]
        self.assertEqual(more["rank_terms"], primary | {"reads": 7})
        # The first peer overlaps both subsequent candidates.
        s = replace(s, nodes=s.nodes+(Node("j","actor","j"),Node("k","buyer","k")))
        noisy = append(s, replace(edge("0","j","decision_role_at","k"),reads=("x0","x1")))
        self.assertEqual(discover(noisy)["ranked"][0]["rank_terms"], primary)
        for update in (dict(start=s.cutoff), dict(end="2001-01-02")):
            self.assertFalse(discover(change(s,"scopeb0",**update))["ranked"])

    def test_corroborating_paths(self):
        s = indirect()
        for i in range(4):
            a, p, t, b = (k+str(i) for k in ("a","pp","tt","b"))
            s = append(replace(s,nodes=s.nodes+(Node(p,"parent",p),Node(t,"supplier",t))),
                       edge("own"+p,a,"owns_shares_in",p),edge("ctl"+p,p,"controls",t),
                       edge("ct"+p,b,"contracted_with",t),edge("pol"+p,b,"review_policy_for",t))
        r = discover(s)
        terms = r["ranked"][0]["rank_terms"]
        self.assertEqual((terms["independent_premise_documents"], terms["useful_steps"],
                          terms["new_contracts"], terms["reads"]), (8, 6, 2, 10))
        self.assertEqual(len(r["ranked"][0]["corroboration"]), 1)
        for reads in (("p0",), ("v","w","x","y")):
            r = discover(change(s, "ownpp0", reads=reads))
            self.assertEqual(r["ranked"][0]["rank_terms"]["independent_witnesses"], 1)
        # Uniqueness is checked for each supplier/contract witness before
        # aggregating independent documentary coverage of one proposed role.
        for n in (12, 13):
            reads = tuple(f"more{i}" for i in range(n - 9))
            result = discover(change(s,"ownpp0",reads=reads))
            ranked = result["ranked"][0]
            self.assertEqual(ranked["rank_terms"]["independent_witnesses"], 2 if n == 12 else 1)
            self.assertEqual(ranked["reads"], 12 if n == 12 else 6)
        # Both paths independently pass, but only one may use peer x0.
        extra = (Node("x2","actor","x2"),Node("y2","buyer","y2"))
        mixed = append(replace(s,nodes=s.nodes+extra),edge("x2","x2","decision_role_at","y2"))
        result = discover(change(mixed,"ownpp0",reads=("x0",)))
        self.assertEqual(result["ranked"][0]["rank_terms"]["uncredited_witnesses"],1)
        version = edge("copy","b0","contracted_with","tt0")
        result = discover(append(s, version))
        self.assertIn("ambiguous_active_fact",result["vetoes"])
        self.assertFalse(any(r["rank_terms"]["new_contracts"] > 1 for r in result["ranked"]
                             if r["candidate"]["source"]=="a0"))

    def test_withheld_comparison_requires_actual_competitor(self):
        role = "decision_role_at"
        base = indirect(equal=True)
        for count in (1, 2, 4):
            visible = tuple(e for e in base.edges if e.relation != role and int(e.id[-1]) < count)
            s = replace(base, edges=visible, provenance={e.id: base.provenance[e.id] for e in visible})
            s = append(s, edge("hidden", "a0", role, "b0"))
            report = withholding(s, role)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["overall"]["total_candidates"], count)
            self.assertEqual(report["overall"]["recovered"], 1)
            self.assertEqual(report["performance_available"], count >= 2)
            if count == 2:
                # The second opportunity is another known positive masked
                # with the first, not a legitimate comparator.
                second = replace(edge("also", "a1", role, "b1"), reads=("hidden",))
                collateral = withholding(append(s, second), role)
                self.assertEqual(collateral["overall"]["total_candidates"], 2)
                self.assertEqual(collateral["audit"]["paired_targets"], 0)
                self.assertFalse(collateral["performance_available"])
                # Different endpoint degree, still the same two opportunities.
                uneven = append(s, edge("extra", "a1", "owns_shares_in", "p3"))
                unmatched = withholding(uneven, role)
                self.assertEqual(unmatched["overall"]["total_candidates"], 2)
                self.assertEqual(unmatched["support_status"], "no_matched_competitor")
                self.assertFalse(unmatched["performance_available"])
        missed = withholding(blinded(), "framework_supplier_of")
        self.assertEqual(missed["support_status"], "target_not_recovered")
        self.assertFalse(missed["performance_available"])
