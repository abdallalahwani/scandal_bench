"""Small inert records. No snapshot loader, search, or investigator."""
from copy import deepcopy
from types import SimpleNamespace as Row
import unittest

from pilot.creator.explanation import explain


class Lookup(dict):
    def __iter__(self):
        raise AssertionError("unexpected full scan")

    keys = values = items = __iter__


def fixture():
    nodes = {key: Row(id=key, canonical=key, kind="lot" if key == "X" else "supplier")
             for key in "ABX"}
    edges = {}
    provenance = {}
    for i, key in enumerate("abc"):
        edges[key] = Row(id=key, source="B" if i == 1 else "A", target="X",
                         relation="r" if i < 2 else "s", reads=("u",) if i < 2 else ("v",),
                         start="2000-01-01", end="2000-01-02", published="2000-01-02")
        provenance[key] = Row(sha256="a" * 64, locator=f"/parts/{i}", open_evidence=None)
    graph = Row(nodes=Lookup(nodes), edges=Lookup(edges), cutoff="2000-01-02",
                degree=lambda x: 2 if x == "X" else 1,
                provenance=Lookup(provenance), observed=lambda a, b: False)
    candidate = Row(source="A", relation="h", target="B", path=("a", "b"),
                    evidence=("c",), motif="m")
    inputs = dict(controls=dict(n=0, baseline=0.0, score=0.5, matched=None),
                  evaluation=dict(change=0, quality=0.5, reasons=["missing"]),
                  assessment=dict(before=("base",), after=("base",), removed=("base",),
                                  missing=("context",), alternative="ordinary",
                                  discriminators=("independent record",)))
    return graph, candidate, inputs


class ExplainTests(unittest.TestCase):
    def setUp(self):
        self.g, self.c, self.args = fixture()

    def render(self):
        return explain(self.g, self.c, **self.args)

    def test_order_and_direction(self):
        g = self.g
        before = deepcopy([g.edges[k] for k in "abc"])
        result = self.render()
        self.assertEqual(result, self.render())
        self.assertEqual([e["id"] for e in result["path"]], ["a", "b"])
        back = result["path"][1]
        self.assertEqual(back["traversal"], {"from": "X", "to": "B"})
        self.assertEqual((back["source"], back["relation"], back["target"]), ("B", "r", "X"))
        self.assertEqual((back["locator"], back["sha256"]), ("/parts/1", "a" * 64))
        self.assertEqual(result["evidence"][0]["id"], "c")
        self.assertEqual(result["budget"]["units"], ["u", "v"])
        self.assertEqual(result["hypothesis"]["add"], result["removal"]["remove"])
        self.assertEqual(result["hypothesis"]["status"], "hypothetical_only")
        self.assertEqual(result["assessment"]["alternative"], "ordinary")
        self.assertEqual(result["assessment"]["missing"], ["context"])
        self.assertEqual(result["controls"], self.args["controls"])
        self.assertEqual(result["evaluation"], self.args["evaluation"])
        self.assertIsNone(result["counterevidence"])
        self.assertTrue(result["shortcut_cues"]["shared_source_units"])
        result["evaluation"]["reasons"].clear()
        self.assertEqual(self.args["evaluation"]["reasons"], ["missing"])
        self.assertEqual(before, [g.edges[k] for k in "abc"])

    def test_read_boundary(self):
        for count in (1, 11, 12, 13):
            self.g.edges["c"].reads = ("u",) + tuple(str(i) for i in range(1, count))
            result = self.render()
            self.assertEqual(result["budget"]["distinct"], count)
            self.assertEqual(result["budget"]["within_limit"], count <= 12)
            self.assertEqual(result["shortcut_cues"]["single_source_unit"], count == 1)

    def test_invalid_observations(self):
        for key, field, bad in [
            ("a", "published", "2000-01-03"), ("a", "start", "2000-01-03"),
            ("a", "start", "2000-02-30"), ("b", "end", "2000-01-01"),
            ("c", "reads", ()), ("c", "reads", ("u", "u")), ("b", "relation", ""),
            ("b", "target", "A"), ("a", "source", "X"), ("b", "source", "A"),
        ]:
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                g, c, args = fixture()
                setattr(g.edges[key], field, bad)
                explain(g, c, **args)

    def test_bad_paths(self):
        for path in (("a",), ("a", "a"), ("b", "a"), ("a", "missing"), ("a",) * 5):
            self.c.path = path
            with self.assertRaises(ValueError):
                self.render()

    def test_filing_and_alias(self):
        self.g.nodes["X"].kind = "filing"
        with self.assertRaises(ValueError):
            self.render()
        self.g.nodes["X"].kind = "lot"
        self.g.nodes["B"].canonical = "A"
        with self.assertRaises(ValueError):
            self.render()

    def test_open_interval(self):
        self.g.edges["b"].end = None
        with self.assertRaises(ValueError):
            self.render()
        self.g.provenance["b"].open_evidence = "/active"
        self.assertEqual(self.render()["path"][1]["open_evidence"], "/active")

    def test_pin_and_locator(self):
        for field, bad in (("sha256", "x" * 64), ("locator", ""), ("locator", "a" * 65537)):
            g, c, args = fixture()
            setattr(g.provenance["c"], field, bad)
            with self.assertRaises(ValueError):
                explain(g, c, **args)
        del self.g.provenance["c"]
        with self.assertRaises(ValueError):
            self.render()

    def test_reject_inconsistent_terms(self):
        for group, field, value in (("controls", "n", True), ("controls", "score", float("nan")),
                                    ("evaluation", "quality", 2), ("assessment", "removed", ())):
            g, c, args = fixture()
            args[group][field] = value
            with self.assertRaises(ValueError):
                explain(g, c, **args)

    def test_preexisting_pair(self):
        self.g.observed = lambda a, b: True
        with self.assertRaises(ValueError):
            self.render()


def indirect():
    """Independent units for the G1 role, transaction, policy and peer facts."""
    g, c, args = fixture()
    g.nodes = Lookup()
    g.edges = Lookup()
    g.provenance = Lookup()
    for name, kind in zip("APSBDEFG",
                          ("actor", "parent", "supplier", "buyer", "actor", "buyer",
                           "actor", "buyer")):
        g.nodes[name] = Row(id=name, kind=kind, canonical=name)
    roles = set()
    for key, source, role, target, unit in (
        ("a", "A", "owns_shares_in", "P", "1"),
        ("b", "P", "controls", "S", "2"),
        ("c", "B", "contracted_with", "S", "3"),
        ("e", "B", "review_policy_for", "S", "4"),
        ("p", "D", "decision_role_at", "E", "5"),
        ("q", "F", "decision_role_at", "G", "6"),
        ("x", "P", "divests", "S", "7"),
        ("y", "A", "delegated_decision_at", "E", "8"),
        ("z", "E", "contracted_with", "S", "9"),
    ):
        g.edges[key] = Row(id=key, source=source, relation=role, target=target,
                           reads=(unit,), start="2000-01-01",
                           published=g.cutoff, end=g.cutoff)
        g.provenance[key] = Row(sha256=unit * 64, locator="/item/" + key, open_evidence=None)
        roles.add((g.nodes[source].kind, role, g.nodes[target].kind))
    g.roles = tuple(Row(source_kind=s, relation=r, target_kind=t) for s, r, t in sorted(roles))
    g.degree = lambda k: 2 if k in "PS" else 1
    c.path, c.evidence = ("a", "b", "c"), ("e",)
    c.motif, c.relation = "indirect_interest", "decision_role_at"
    args["assessment"].update(peer_ids=("p", "q"), counterevidence_ids=(),
                              before=("check_contract_review",), removed=("check_contract_review",),
                              after=("check_contract_review", "review_indirect_interest"), missing=())
    args["assessment"]["reachability"] = {
        "before": dict(count=0, paths=()), "after": dict(count=1, paths=(("@virtual", "c"),)),
        "removed": dict(count=0, paths=())}
    args["controls"].update(n=3, score=.25, baseline=.125, matched=.125,
                            simple=0, typed_three=1, score_three=.25)
    args["evaluation"].update(change=1, quality=1, reasons=[])
    return g, c, args


class IndirectTests(unittest.TestCase):
    def test_three_hops(self):
        g, c, args = indirect()
        r = explain(g, c, **args)
        self.assertEqual([(s["traversal"]["from"], s["traversal"]["to"])
                          for s in r["path"]], [("A", "P"), ("P", "S"), ("S", "B")])
        self.assertEqual(r["path"][-1]["source"], "B")
        self.assertEqual(r["path"][-1]["target"], "S")
        self.assertEqual(r["budget"]["units"], list("123456"))
        self.assertEqual(r["controls"]["simple"], 0)
        self.assertEqual(r["controls"]["typed_three"], 1)
        self.assertEqual(r["assessment"]["removed"], ["check_contract_review"])
        self.assertEqual(r["assessment"]["after"], ["check_contract_review", "review_indirect_interest"])
        for step in r["path"] + r["evidence"]:
            self.assertEqual(step["locator"], "/item/" + step["id"])
            self.assertEqual(step["published"], g.cutoff)
            self.assertEqual(step["sha256"], step["reads"][0] * 64)

    def test_counterevidence_and_peers_count_once(self):
        g, c, args = indirect()
        args["assessment"].update(counterevidence_ids=("x",), supporting_ids=("c",),
                                  after=("check_contract_review",), missing=("contradiction",))
        args["evaluation"].update(change=0, quality=0, reasons=["contradiction"])
        g.edges["x"].reads = tuple("789abcdef")
        r = explain(g, c, **args)
        self.assertEqual(r["counterevidence"], ["x"])
        self.assertEqual([s["id"] for s in r["evidence"]], list("epqx"))
        self.assertEqual(r["budget"]["distinct"], 15)
        self.assertFalse(r["budget"]["within_limit"])
        self.assertEqual(r["evaluation"]["reasons"], ["contradiction"])
        self.assertEqual(r["controls"]["score"], .25)

    def test_no_implicit_scoring_or_search(self):
        g, c, args = indirect()
        r = explain(g, c)
        for key in ("controls", "assessment", "evaluation", "counterevidence"):
            self.assertIsNone(r[key])
        self.assertIsNone(r["removal"]["inquiry_restored"])
        self.assertEqual(r["budget"]["distinct"], 4)

    def test_undeclared_expired_and_unknown_roles(self):
        for key, field, value in (("a", "relation", "controls"), ("p", "end", "1999-01-01"),
                                  ("b", "published", "2000-02-01")):
            g, c, args = indirect()
            setattr(g.edges[key], field, value)
            with self.assertRaises(ValueError):
                explain(g, c, **args)
        g, c, args = indirect()
        args["assessment"]["counterevidence_ids"] = ("unknown",)
        with self.assertRaises(ValueError):
            explain(g, c, **args)

    def test_contrary_route_survives_removal(self):
        g, c, args = indirect()
        a = args["assessment"]
        a.update(counterevidence_ids=("y", "z"), missing=("equivalent_supplier_authority",),
                 after=a["before"])
        args["evaluation"].update(change=0, quality=0, reasons=["counterevidence"])
        for stage in ("before", "removed"):
            a["reachability"][stage] = dict(count=1, paths=(("y", "z"),))
        a["reachability"]["after"] = dict(count=2, paths=(("y", "z"), ("@virtual", "c")))
        r = explain(g, c, **args)
        self.assertEqual(r["reachability_delta"], dict(delta=1, new_contract_ids=["c"], restored=True))
        self.assertEqual(r["assessment"]["reachability"]["removed"]["paths"], [["y", "z"]])
        self.assertEqual(r["evaluation"]["change"], 0)
        self.assertEqual(r["budget"]["distinct"], 8)

    def test_bad_traces(self):
        for stage, count, paths in (
                ("before", 1, (("@virtual", "c"),)),
                ("after", 2, (("@virtual", "c"),)),
                ("after", 2, (("@virtual", "c"), ("@virtual", "c"))),
                ("after", 1, (("@virtual", "e"),)),
                ("after", 1, (("not_cited", "c"),)),
                ("after", 0, ()),
                ("removed", 1, (("y", "z"),))):
            g, c, args = indirect()
            args["assessment"]["reachability"][stage] = dict(count=count, paths=paths)
            with self.subTest(stage=stage, paths=paths), self.assertRaises(ValueError):
                explain(g, c, **args)

    def test_virtual_never_an_observation(self):
        g, c, args = indirect()
        g.edges["@virtual"] = Row(**vars(g.edges["a"]))
        g.edges["@virtual"].id = "@virtual"
        g.provenance["@virtual"] = g.provenance["a"]
        c.path = ("@virtual", "b", "c")
        with self.assertRaises(ValueError):
            explain(g, c, **args)

    def test_diagnostic_shortcut(self):
        g, c, args = indirect()
        c.motif, c.evidence = "framework_control", ()
        g.nodes["A"].kind, g.nodes["P"].kind, g.nodes["S"].kind = "parent", "supplier", "lot"
        del g.roles
        g.edges["a"].relation = "controls"
        g.edges["b"].relation = "framework_supplier_of"
        g.edges["c"].relation = "framework_buyer_for"
        g.edges["x"].source, g.edges["x"].target = "B", "P"
        g.edges["x"].relation = "contracted_with"
        for key in "bcx":
            g.edges[key].reads = ("notice",)
            g.provenance[key].sha256 = "b" * 64
        args["evaluation"] = dict(change=0, quality=0, reasons=["structural_only"],
                                  diagnostics=dict(shorter_contract_ids=("x",)))
        del args["assessment"]
        r = explain(g, c, **args)
        self.assertEqual(r["budget"]["distinct"], 2)
        self.assertTrue(r["shortcut_cues"]["shared_source_pin"])
        self.assertEqual(r["shortcut_cues"]["cited_two_step_routes"],
                         [dict(via="P", first_ids=["a"], second_ids=["x"])])
        self.assertIsNone(r["reachability_delta"])

    def test_positive_requires_supported_inquiry(self):
        for missing in ("assessment", "reachability", "increment", "peers", "policy",
                        "independence", "timing", "alternative", "discriminators"):
            g, c, args = indirect()
            a = args["assessment"]
            if missing == "assessment":
                del args["assessment"]
            elif missing == "increment":
                a["after"] = a["before"]
            elif missing == "peers":
                a["peer_ids"] = ("p",)
            elif missing == "policy":
                c.evidence = ()
            elif missing == "independence":
                g.edges["q"].reads = g.edges["b"].reads
            elif missing == "timing":
                g.edges["e"].start = g.cutoff
            else:
                del a[missing]
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                explain(g, c, **args)

    def test_zero_change_still_requires_virtual_witness(self):
        g, c, args = indirect()
        a = args["assessment"]
        a.update(after=a["before"], missing=("context",))
        args["evaluation"].update(change=0, quality=0, reasons=["context"])
        self.assertEqual(explain(g, c, **args)["reachability_delta"]["delta"], 1)
        a["reachability"]["after"] = {"count": 0, "paths": ()}
        with self.assertRaises(ValueError):
            explain(g, c, **args)

    def test_omitted_competing_route_in_cited_facts(self):
        for change in (0, 1):
            g, c, args = indirect()
            args["assessment"].update(supporting_ids=("y", "z"))
            args["evaluation"]["change"] = change
            with self.assertRaisesRegex(ValueError, "competing route"):
                explain(g, c, **args)

    def test_positive_peer_buyers_and_joint_budget(self):
        for target in ("E", "B"):
            g, c, args = indirect()
            g.edges["q"].target = target
            with self.assertRaisesRegex(ValueError, "peer evidence"):
                explain(g, c, **args)
        g, c, args = indirect()
        g.edges["q"].reads = tuple("6789abc")
        self.assertEqual(explain(g, c, **args)["budget"]["distinct"], 12)
        g.edges["q"].reads += ("d",)
        with self.assertRaisesRegex(ValueError, "unsupported positive"):
            explain(g, c, **args)
