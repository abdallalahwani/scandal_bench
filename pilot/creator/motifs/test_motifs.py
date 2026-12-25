"""Anonymous software-only fixtures."""
from dataclasses import replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from ..graph import Graph
from ..schema import Edge, Node, Provenance, Role, Snapshot
from . import assess, enumerate_candidates, kernel


DAY = "2004-05-06"
EARLY = "2004-05-01"


def row(key, source, relation, target, **changes):
    return replace(Edge(key, source, relation, target, EARLY, DAY, EARLY, (key,)), **changes)


def graph(kinds, rows, copies=None, roles=()):
    copies = copies or {}
    nodes = tuple(Node(k, v, k) for k, v in kinds.items())
    pins = {r.id: Provenance(sha256(copies.get(r.id, r.id).encode()).hexdigest(), "/" + r.id)
            for r in rows}
    return Graph(Snapshot(nodes, tuple(rows), DAY, pins, roles))


KINDS = dict(a="actor", p="parent", s="supplier", b="buyer", x="actor", y="actor",
             u="buyer", v="buyer")
FACTS = (row("o", "a", "owns_shares_in", "p"),
         row("c", "p", "controls", "s"),
         row("k", "b", "contracted_with", "s"),
         row("r", "b", "review_policy_for", "s"),
         row("x", "x", "decision_role_at", "u"),
         row("y", "y", "decision_role_at", "v"))


def one(g):
    c, = enumerate_candidates(g)
    return assess(g, c)


class Indirect(TestCase):
    def test_independent_reach_and_restoration(self):
        g = graph(KINDS, FACTS)
        original = (dict(g.edges), dict(g.provenance), g.incident("a"))
        self.assertFalse(set(g.neighbors("a")) & set(g.neighbors("b")))
        a = one(g)
        self.assertFalse(a["missing"])
        self.assertEqual(a["interval"], (EARLY, DAY))
        self.assertEqual(a["before"], ("check_contract_review",))
        self.assertEqual(a["after"], a["before"] + ("review_indirect_interest",))
        self.assertEqual(a["removed"], a["before"])
        reach = a["reachability"]
        self.assertEqual(reach["before"], reach["removed"])
        self.assertEqual(reach["before"]["count"], 0)
        self.assertEqual(reach["after"]["paths"], (("@virtual", "k"),))
        self.assertEqual(a, one(graph(KINDS, FACTS[::-1])))
        self.assertEqual(original, (g.edges, g.provenance, g.incident("a")))

    def test_missing_or_dependent(self):
        for rows, copies in [
                (FACTS[:3]+FACTS[4:], {}), (FACTS[:-1], {}),
                (FACTS, {"r": "o"}), (FACTS, {"x": "k"}), (FACTS, {"x": "y"}),
                (FACTS[:-1]+(replace(FACTS[-1], source="x"),), {}),
                ((replace(FACTS[0], reads=("r",)),)+FACTS[1:], {}),
                (FACTS+(replace(FACTS[2], id="other"),), {})]:
            with self.subTest(rows=rows, copies=copies):
                result = one(graph(KINDS, rows, copies))
                self.assertTrue(result["missing"])
                self.assertEqual(result["before"], result["after"])

    def test_no_backdating(self):
        for i in (0, 1, 3):
            rows = list(FACTS)
            rows[i] = replace(rows[i], start=DAY)
            self.assertIn("no_prior_interest_or_policy", one(graph(KINDS, rows))["missing"])
        for changes in (dict(end=EARLY), dict(published="2004-05-07"),
                        dict(source="p", target="a")):
            self.assertFalse(list(enumerate_candidates(
                graph(KINDS, (replace(FACTS[0], **changes),) + FACTS[1:]))))

    def test_observed_equivalents(self):
        for extra in (row("z", "a", "decision_role_at", "b"),
                      row("z", "a", "delegated_decision_at", "b"),
                      row("z", "b", "independent_clearance_for", "a"),
                      row("z", "a", "decision_role_at", "b", end=EARLY)):
            self.assertFalse(list(enumerate_candidates(graph(KINDS, FACTS+(extra,)))))

    def test_alternate_supplier_authority(self):
        g = graph(KINDS, FACTS + (row("d", "a", "delegated_decision_at", "v"),
                                  row("e", "v", "contracted_with", "s")))
        a = one(g)
        self.assertIn("equivalent_supplier_authority", a["missing"])
        self.assertEqual(a["counterevidence_ids"], ("d", "e"))
        self.assertEqual(a["reachability"]["before"]["paths"], (("d", "e"),))

    def test_forged(self):
        g = graph(KINDS, FACTS)
        c, = enumerate_candidates(g)
        for invalid in (replace(c, path=c.path[::-1]), replace(c, target="v"),
                        replace(c, relation="controls"), replace(c, evidence=())):
            with self.assertRaises(ValueError):
                assess(g, invalid)


def members(n):
    return graph({"l":"lot", **{str(i):"supplier" for i in range(n)}},
                 tuple(row(str(i), str(i), "framework_supplier_of", "l") for i in range(n)))


class Diagnostics(TestCase):
    def test_directions_alternates_aliases(self):
        kinds = dict(a="supplier", b="supplier", l="lot", q="lot")
        rows = tuple(row(x+y, x, "framework_supplier_of", y) for x in "ab" for y in "lq")
        g = graph(kinds, rows+(replace(rows[0], id="z"),))
        candidates = tuple(enumerate_candidates(g))
        self.assertEqual(len(candidates), 4)
        self.assertEqual({c.path for c in candidates},
                         {("al","bl"), ("bl","al"), ("aq","bq"), ("bq","aq")})
        for c in candidates:
            self.assertIn("framework_only", assess(g,c)["missing"])
        self.assertFalse(tuple(enumerate_candidates(graph(kinds, rows[1:3]))))
        alias = Node("alias","supplier","a")
        self.assertFalse(tuple(enumerate_candidates(Graph(Snapshot(
            tuple(g.nodes.values())+(alias,), tuple(g.edges.values()), DAY, g.provenance)))))

    def test_framework_shortcut(self):
        g = graph(dict(p="parent",s="supplier",b="buyer",l="lot"),
                  (FACTS[1], FACTS[2], row("s","s","framework_supplier_of","l",reads=("k",)),
                   row("b","b","framework_buyer_for","l",reads=("k",))))
        a = one(g)
        self.assertEqual(a["counterevidence_ids"], ("k",))
        self.assertIn("shared_framework_source", a["missing"])
        self.assertIn("shorter_contract_route", a["missing"])

    def test_no_derived_anomaly(self):
        g = graph(dict(a="supplier",b="supplier",l="lot"),
                  (row("a","a","awarded","l"),row("b","b","unsuccessful","l")),
                  roles=(Role("supplier","awarded","lot"), Role("supplier","unsuccessful","lot"),
                         Role("supplier","subcontract_to","supplier")))
        self.assertIn("insufficient_raw_economics", one(g)["missing"])

    def test_caps(self):
        for cap in ("MAX_JOINS", "MAX_PROPOSALS"):
            g = members(4)
            with patch.object(kernel, cap, 5):
                self.assertEqual(len(list(enumerate_candidates(g))), 5)
            reason = "join_limit" if cap == "MAX_JOINS" else "proposal_limit"
            self.assertEqual(g.stats["motif_paths"], 12)
            self.assertEqual(g.stats["motif_skipped_"+reason], 7)
        g = members(65)
        self.assertFalse(list(enumerate_candidates(g)))
        self.assertEqual(g.stats["motif_joins"], 0)
        self.assertEqual(g.stats["motif_skipped_hub"], 65*64)
        self.assertEqual(len(list(enumerate_candidates(members(64)))), 64*63)

    def test_three_hop_middle_hub(self):
        kinds = dict(KINDS)
        extra = []
        for i in range(63):
            kinds[str(i)] = "supplier"
            extra.append(row(str(i),"p","controls",str(i)))
        g = graph(kinds, FACTS+tuple(extra))
        self.assertFalse(list(enumerate_candidates(g)))
        self.assertEqual(g.stats["motif_skipped_hub"], 1)
        self.assertEqual(g.stats["motif_joins"], 0)

    def test_raw_limit(self):
        g = graph(dict(a="supplier", b="supplier", l="lot"),
                  tuple(row(str(i), "ab"[i%2], "framework_supplier_of", "l")
                        for i in range(257)))
        self.assertFalse(list(enumerate_candidates(g)))
        self.assertEqual(g.stats["motif_skipped_incident_limit"], 2)

    def test_parallel_centers_preserved(self):
        g = graph(dict(KINDS, q="parent"),
                  FACTS+(row("z","a","owns_shares_in","q"),row("w","q","controls","s")))
        proposals = list(enumerate_candidates(g))
        self.assertEqual({c.path for c in proposals}, {("o","c","k"), ("z","w","k")})
        self.assertEqual(g.stats["motif_paths"], 2)

    def test_peer_limit_never_accepts_partial_group(self):
        kinds = dict(KINDS)
        extra = []
        for i in range(255):
            x, y = "x"+str(i), "y"+str(i)
            kinds.update({x:"actor",y:"buyer"})
            extra.append(row(x,x,"decision_role_at",y))
        self.assertIn("peer_index_limit", one(graph(kinds,FACTS+tuple(extra)))["missing"])

    def test_reusable_reverse_center(self):
        g = graph(KINDS, FACTS)
        reverse = kernel.Pattern("reverse", ("buyer","supplier","parent","actor"),
                                 (kernel.Step("contracted_with"),kernel.Step("controls",False),
                                  kernel.Step("owns_shares_in",False)), "other")
        self.assertEqual(list(kernel.matches(g,(reverse,))),
                         [(reverse,"b","a",("k","c","o"))])

    def test_peer_joint_feasibility(self):
        kinds = dict(KINDS, early="actor", first="buyer")
        for reads in (("x","y"), tuple(str(i) for i in range(8))):
            early = row("0","early","decision_role_at","first",reads=reads)
            a = one(graph(kinds, FACTS+(early,)))
            self.assertEqual(a["peer_ids"], ("x","y"))
            self.assertFalse(a["missing"])
        for buyer in ("b","u"):
            self.assertTrue(one(graph(KINDS, FACTS[:-1]+(
                replace(FACTS[-1],target=buyer),)))["missing"])

    def test_exact_joint_budget(self):
        rows = FACTS[:-1]+(replace(FACTS[-1],reads=tuple(str(i) for i in range(7))),)
        self.assertFalse(one(graph(KINDS,rows))["missing"])
        self.assertTrue(one(graph(KINDS,rows[:-1]+(
            replace(rows[-1],reads=rows[-1].reads+("eighth",)),)))["missing"])

    def test_restricted_signatures(self):
        from ..graph import DEFAULT_ROLES
        kinds = dict(KINDS,l="lot",t="supplier")
        rows = FACTS + (row("m","s","framework_supplier_of","l"),
                        row("n","t","framework_supplier_of","l"),
                        row("h","b","framework_buyer_for","l"),
                        row("w","s","awarded","l"),row("l","t","unsuccessful","l"))
        restricted = tuple(r for r in DEFAULT_ROLES
                           if r.relation not in ("decision_role_at","subcontract_to"))
        g = graph(kinds, rows, roles=restricted)
        self.assertEqual(list(enumerate_candidates(g)), [])
        self.assertEqual(g.stats["motif_skipped_undeclared_role"], 5)
        self.assertEqual(g.stats["motif_paths"], 5)
        self.assertEqual(g.stats["motif_proposals"], 0)
        restored = graph(kinds,rows)
        results = {(c.motif,c.source):assess(restored,c)
                   for c in enumerate_candidates(restored)}
        self.assertEqual(len(results),5)
        self.assertIn("parent_policy_scope_unverified",
                      results["framework_control","p"]["missing"])
        self.assertNotIn("performance_award",results["framework_overlap","s"]["missing"])
        self.assertNotIn("unsuccessful_bidder",results["framework_overlap","s"]["missing"])

    def test_malformed_competing_observation(self):
        for bad in (replace(FACTS[2], id="z", reads=()),
                    row("z","a","delegated_decision_at","u",reads=())):
            a = one(graph(KINDS, FACTS+(bad,)))
            self.assertIn("unresolved_observations",a["missing"])
            self.assertEqual(a["before"],a["after"])

    def test_parallel_source_permutation(self):
        for name in ("0","z"):
            for copies in ({name:"b"}, {}):
                rows = (FACTS[1],row("a","s","framework_supplier_of","l"),
                        row("b","b","framework_buyer_for","l"),
                        row(name,"s","framework_supplier_of","l",
                            reads=(name if copies else "b",)))
                a = one(graph(dict(p="parent",s="supplier",l="lot",b="buyer"),rows,copies))
                self.assertIn("shared_framework_source", a["missing"])
                self.assertIn("review_policy_for", a["missing"])
                self.assertEqual(len(a["supporting_ids"]),1)
