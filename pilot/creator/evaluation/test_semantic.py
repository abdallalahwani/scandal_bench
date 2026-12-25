"""Synthetic G1 software controls using shared graph, motifs and rankers."""
from dataclasses import replace
from functools import partial
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from pilot.creator.controls import compare_pool
from pilot.creator.evaluation import blind, evaluate, opportunities
from pilot.creator.graph import Graph
from pilot.creator.motifs import enumerate_candidates
from pilot.creator.schema import Edge, Node, Provenance, Snapshot


DAY = "2001-01-02"
EARLY = "2001-01-01"


def edge(i, a, role, b):
    return Edge(i, a, role, b, EARLY, DAY, DAY, (i,))


def witness(i):
    return [edge("own"+i, "a"+i, "owns_shares_in", "p"+i),
            edge("control"+i, "p"+i, "controls", "s"+i),
            edge("contract"+i, "b"+i, "contracted_with", "s"+i),
            edge("policy"+i, "b"+i, "review_policy_for", "s"+i)]


def peers():
    return [edge("peer"+i,"a"+i,"decision_role_at","b"+i) for i in ("x","y")]


def raw(rows, alias=None, pins=None):
    kinds = dict(a="actor", p="parent", s="supplier", b="buyer", l="lot")
    names = sorted({x for r in rows for x in (r.source, r.target)})
    nodes = tuple(Node(n,kinds[n[0]],(alias or {}).get(n,n)) for n in names)
    provenance = {r.id: Provenance(sha256((pins or {}).get(r.id,r.id).encode()).hexdigest(),
                                   "/"+r.id) for r in rows}
    return Snapshot(nodes,tuple(rows),DAY,provenance)


def make(*args, **kwargs):
    return Graph(raw(*args, **kwargs))


class Semantic(TestCase):
    def setUp(self):
        self.rows = witness("0")+peers()

    def test_real_code_indirect_reach_zero_common_neighbors(self):
        rows = peers()
        for i in "0123":
            rows.extend(witness(i))
            if i != "0":
                rows.append(edge("extra"+i,"bz"+i,"contracted_with","s"+i))
        g = make(rows)
        candidates = list(enumerate_candidates(g))
        c = next(c for c in candidates if c.source=="a0")
        observed = set(g.edges)
        result = evaluate(g,c)
        self.assertEqual((result["reasons"],result["quality"],result["change"]),([],1.,1.))
        reach = result["assessment"]["reachability"]
        self.assertEqual([reach[s]["count"] for s in ("before","after","removed")],[0,1,0])
        self.assertEqual(reach["after"]["paths"],(("@virtual","contract0"),))
        self.assertEqual(set(g.edges),observed)
        self.assertFalse(g.observed("a0","b0"))
        row = compare_pool(g,candidates)[c.source,c.relation,c.target]
        self.assertEqual((row["simple"],row["n"]),(0,3))
        self.assertGreater(row["score"],row["baseline"])

    def test_missing_time_independence_and_roles(self):
        for edited in (
            self.rows[:3]+peers(), self.rows[:-1],
            [replace(self.rows[0], start=DAY)]+self.rows[1:],
            [replace(self.rows[0], reads=("policy0",))]+self.rows[1:],
            self.rows[:-1]+[replace(self.rows[-1],source="ax")],
            self.rows+[edge("alt","a0","delegated_decision_at","bx"),
                       edge("other","bx","contracted_with","s0")],
        ):
            g = make(edited)
            result = evaluate(g,next(c for c in enumerate_candidates(g) if c.target=="b0"))
            self.assertTrue(result["reasons"])
            self.assertEqual((result["quality"],result["change"]),(0.,0.))
        g = make(self.rows,pins={"peerx":"contract0"})
        self.assertIn("insufficient_role_peers",evaluate(g,next(enumerate_candidates(g)))["reasons"])

    def test_no_candidate_for_alias_future_reverse_or_prior_link(self):
        for g in (make(self.rows,alias={"a0":"ax"}),
                  make([replace(self.rows[0],published="2001-01-03")]+self.rows[1:]),
                  make([replace(self.rows[0],end=EARLY)]+self.rows[1:]),
                  make([replace(self.rows[0],source="p0",target="a0")]+self.rows[1:]),
                  make(self.rows+[edge("existing","a0","delegated_decision_at","b0")]),
                  make(self.rows+[edge("clear","b0","independent_clearance_for","a0")])):
            self.assertFalse(any(c.source=="a0" and c.target=="b0" for c in enumerate_candidates(g)))

    def test_no_credit_for_scripted_change(self):
        g = make(self.rows)
        c = next(enumerate_candidates(g))
        good = evaluate(g,c)["assessment"]
        for delta in (dict(after=good["before"]), dict(removed=good["after"]),
                      dict(reachability={}), dict(alternative=" "),dict(discriminators=()),
                      dict(peer_ids=("peerx","peerx")),dict(counterevidence_ids=("own0",))):
            with patch("pilot.creator.motifs.assess", return_value={**good, **delta}):
                self.assertTrue(evaluate(g,c)["reasons"])

    def test_framework_stays_structural(self):
        rows = [edge("c","p","controls","s"),edge("f","s","framework_supplier_of","l"),
                edge("b","b","framework_buyer_for","l"),edge("d","b","contracted_with","s"),
                edge("other","s2","framework_supplier_of","l")]
        g = make([rows[0]]+[replace(r,reads=("notice",)) for r in rows[1:]])
        outputs = {c.motif:evaluate(g,c) for c in enumerate_candidates(g)}
        self.assertEqual(outputs["framework_overlap"]["change"],0)
        result = outputs["framework_control"]
        self.assertEqual(result["diagnostics"]["shorter_contract_ids"],("d",))
        self.assertTrue(result["diagnostics"]["shared_notice"])
        self.assertEqual(result["quality"],0)

    def test_blind_known_role_and_three_unlabeled_degree_matches(self):
        rows = [e for i in "0123" for e in witness(i)]
        role = "decision_role_at"
        rows.append(edge("known","a0",role,"b0"))

        def score(g, candidates):
            self.assertNotIn("known",g.provenance)
            self.assertFalse(g.observed("a0","b0"))
            self.assertEqual(len(candidates),4)
            return compare_pool(g,candidates)

        def run(observations):
            return blind(raw(observations),Graph,partial(opportunities,relation=role),
                         score,frozenset({role}))

        result = run(rows)
        self.assertEqual(result, run(rows[::-1]))
        collateral = replace(edge("extra", "bz", "contracted_with", "sz"), reads=("known",))
        shared = run(rows + [collateral])
        self.assertTrue(shared["audit"]["shared_source"])
        self.assertEqual(shared["overall"], result["overall"])
        self.assertEqual(result["audit"]["paired_targets"],1)
        self.assertEqual(result["matched"][0]["competitors"],3)
        for name in ("simple","graph","matched","hub"):
            rank = result["overall"]["methods"][name]["ranks"][0]
            self.assertEqual((rank["best"],rank["worst"]),(1,4))

    def test_policy_and_peer_scope(self):
        for change in (dict(end=EARLY), dict(published="2001-01-03"),
                       dict(start=DAY), dict(target="s1"), dict(source="b1")):
            with self.subTest(policy=change):
                rows = self.rows.copy()
                rows[3] = replace(rows[3], **change)
                g = make(rows)
                result = evaluate(g, next(enumerate_candidates(g)))
                self.assertEqual((result["change"], result["quality"]), (0., 0.))
        for buyer in ("b0", "bx"):
            rows = self.rows[:-1] + [replace(self.rows[-1], target=buyer)]
            g = make(rows)
            c = next(enumerate_candidates(g))
            self.assertIn("insufficient_role_peers", evaluate(g, c)["reasons"])
            # A faulty upstream selection cannot make the pair acceptable.
            good = make(self.rows)
            with patch("pilot.creator.motifs.assess", return_value=evaluate(good,c)["assessment"]):
                self.assertIn("invalid_role_peer", evaluate(g,c)["reasons"])

    def test_feasible_peers_survive_early_overlapping_record(self):
        costly = replace(edge("first", "az", "decision_role_at", "bz"),
                         reads=("peerx", "peery"))
        g = make([costly] + self.rows)
        result = evaluate(g, next(enumerate_candidates(g)))
        self.assertEqual(result["change"], 1.)
        self.assertEqual(set(result["assessment"]["peer_ids"]), {"peerx", "peery"})

    def test_parallel_contract_requires_unique_raw_witness(self):
        g = make(self.rows + [replace(self.rows[2], id="other", reads=("distinct",))])
        c = next(c for c in enumerate_candidates(g) if c.path[-1] == "contract0")
        self.assertEqual(evaluate(g, c)["change"], 0.)
        scripted = evaluate(make(self.rows), c)["assessment"]
        with patch("pilot.creator.motifs.assess", return_value=scripted):
            result = evaluate(g, c)
            self.assertIn("not_unique_increment", result["reasons"])
            self.assertEqual(result["quality"], 0.)
