"""Opaque fixtures only. No source loader or case inputs."""

from collections import Counter
from dataclasses import replace
import unittest

from .graph import Graph
from .schema import Edge, Node, Provenance, Role, Snapshot


DAY = "2000-02-29"
NODES = (Node("C", "lot", "C"), Node("A", "supplier", "A"),
         Node("B", "lot", "B"), Node("D", "buyer", "D"))
ROLE = "framework_supplier_of"
EDGE = Edge("x", "A", ROLE, "B", DAY, None, DAY, ("u",))


PIN = Provenance("a" * 64, "L", "O")


def fixture(nodes, edges, cutoff):
    closed = replace(PIN, open_evidence=None)
    return Snapshot(nodes, edges, cutoff, {
        edge.id: PIN if edge.end is None else closed for edge in edges
    })


class GraphTests(unittest.TestCase):
    def test_deterministic_incident_and_parallel(self):
        edges = (EDGE, replace(EDGE, id="w"),
                 replace(EDGE, id="z", target="C", end=DAY),
                 replace(EDGE, id="v"))
        for nodes, rows in [(NODES, edges), (NODES[::-1], edges[::-1])]:
            graph = Graph(fixture(nodes, rows, DAY))
            self.assertEqual(graph.cutoff, DAY)
            self.assertEqual(tuple(graph.nodes), tuple("ABCD"))
            self.assertEqual(tuple(graph.edges), tuple("vwxz"))
            self.assertEqual(graph.incident("A"), tuple(graph.edges.values()))
            self.assertEqual(graph.neighbors("A"), ("B", "C"))
            self.assertEqual(graph.degree("A"), 2)
            self.assertEqual(graph.degree("B"), 1)
            self.assertEqual(graph.incident("D"), ())
            self.assertEqual(graph.neighbors("D"), ())
            self.assertEqual(graph.rejected, Counter())

    def test_inactive_observations_still_block(self):
        for reason, changes in [
            ("invalid_date", dict(start="2000-02-30")),
            ("invalid_date", dict(end="")),
            ("invalid_interval", dict(end="2000-02-28")),
            ("future", dict(start="2000-03-01")),
            ("expired", dict(start="2000-02-01", end="2000-02-28")),
            ("invalid_reads", dict(reads=())),
            ("invalid_reads", dict(reads=("u", "u"))),
        ]:
            with self.subTest(changes=changes):
                graph = Graph(fixture(NODES, (replace(EDGE, **changes),), DAY))
                self.assertEqual(graph.rejected, Counter({reason: 1}))
                self.assertFalse(graph.edges)
                self.assertEqual(graph.degree("A"), 0)
                self.assertTrue(graph.observed("B", "A"))
                self.assertTrue(graph.blocked("A", ROLE, "B"))
                self.assertFalse(graph.blocked("B", ROLE, "A"))
                self.assertEqual(graph.blocked_pairs, {("A", "B")})

    def test_inclusive_open_end_and_known_later_end(self):
        for end in (None, DAY, "2000-03-01"):
            graph = Graph(fixture(NODES, (replace(EDGE, end=end),), DAY))
            self.assertEqual(graph.degree("A"), 1)

    def test_alias_non_entity_missing_and_self(self):
        nodes = NODES + (Node("P", "document", "P"), Node("Q", "lot", "C"))
        edges = tuple(replace(EDGE, id=k, target=k) for k in "PACQX")
        graph = Graph(fixture(nodes, edges, DAY))
        self.assertEqual(tuple(graph.nodes), ("A", "B", "D"))
        self.assertEqual(graph.degree("A"), 0)
        self.assertEqual(graph.rejected, Counter(non_entity=1, alias=3, missing_endpoint=4))
        self.assertEqual(len(graph.blocked_links), len(edges))

    def test_caps_before_filtering_and_distinct_degree(self):
        rows = (EDGE, replace(EDGE, id="y"))
        snapshot = fixture(NODES, rows, DAY)
        self.assertEqual(Graph(snapshot, max_degree=1).degree("A"), 1)
        with self.assertRaises(ValueError):
            Graph(fixture(NODES, (EDGE, replace(EDGE, id="z", target="C")), DAY),
                  max_degree=1)
        with self.assertRaises(ValueError):
            Graph(snapshot, max_nodes=3)
        with self.assertRaises(ValueError):
            Graph(replace(snapshot, edges=(replace(EDGE, start="X"),)), max_edges=0)

    def test_invalid_cutoff_and_duplicate_ids(self):
        for snapshot in (fixture(NODES, (), "2000-02-30"),
                         fixture(NODES, (EDGE, EDGE), DAY),
                         fixture(NODES + NODES, (), DAY)):
            with self.assertRaises(ValueError):
                Graph(snapshot)

    def test_future_publication_unavailable(self):
        future = replace(EDGE, id="z", target="C", published="2000-03-01")
        graph = Graph(fixture(NODES, (future, EDGE), DAY))
        self.assertFalse(graph.observed("C", "A"))
        self.assertEqual(graph.neighbors("A"), ("B",))
        self.assertEqual(graph.provenance, {"x": PIN})
        self.assertEqual(graph.rejected, Counter(future=1))
        self.assertEqual(graph.stats, Counter())
        graph.stats["joins"] += 1
        self.assertEqual(graph.stats["joins"], 1)

    def test_provenance_exact_coverage_and_open_support(self):
        for pins in [{"x": PIN, "q": PIN}, {"x": None},
                     {"x": replace(PIN, sha256="A" * 64)},
                     {"x": replace(PIN, sha256="z" * 64)},
                     {"x": replace(PIN, sha256="a" * 63)},
                     {"x": replace(PIN, locator=" ")},
                     {"x": replace(PIN, open_evidence=None)},
                     {"x": replace(PIN, open_evidence=" ")}]:
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                Graph(Snapshot(NODES, (EDGE,), DAY, pins))
        closed = replace(EDGE, end=DAY)
        with self.assertRaises(ValueError):
            Graph(Snapshot(NODES, (closed,), DAY, {"x": PIN}))
        pin = replace(PIN, open_evidence=None)
        graph = Graph(Snapshot(NODES, (closed,), DAY, {"x": pin}))
        self.assertEqual(graph.provenance["x"], pin)

    def test_missing_pin_rejects_snapshot(self):
        rows = (EDGE, replace(EDGE, id="y", target="C"))
        with self.assertRaisesRegex(ValueError, "missing=1"):
            Graph(Snapshot(NODES, rows, DAY, {"x": PIN}))

    def test_role_declarations_replace_defaults(self):
        roles = (Role("K", "R", "Y"), Role("K", "R", "X"))
        nodes = tuple(Node(k, k, k) for k in "KYX") + NODES
        rows = (EDGE, replace(EDGE, id="a", source="K", relation="R", target="Y"),
                replace(EDGE, id="b", source="K", relation="R", target="X"),
                replace(EDGE, id="c", source="Y", relation="R", target="K"))
        graph = Graph(replace(fixture(nodes, rows, DAY), roles=roles))
        self.assertEqual(graph.roles, roles[::-1])
        self.assertEqual(graph.neighbors("K"), ("X", "Y"))
        self.assertEqual(tuple(graph.edges), ("a", "b"))
        self.assertEqual(graph.rejected["invalid_role"], 1)
        self.assertNotIn("A", graph.nodes)

    def test_invalid_roles_and_source_nodes(self):
        role = Role("X", "R", "Y")
        for roles in ((role, role), (Role("K", "R", "filing"),),
                      (Role("source_document", "R", "K"),), (Role("", "R", "K"),)):
            with self.subTest(roles=roles), self.assertRaises(ValueError):
                Graph(Snapshot((), (), DAY, roles=roles))

    def test_framework_diagnostic_keeps_shortcut_and_shared_notice(self):
        nodes = NODES + (Node("P", "parent", "P"),)
        rows = (EDGE, replace(EDGE, id="y", source="D", relation="framework_buyer_for"),
                replace(EDGE, id="z", source="D", relation="contracted_with", target="A"),
                replace(EDGE, id="w", source="P", relation="controls", target="A"))
        graph = Graph(fixture(nodes, rows, DAY))
        self.assertEqual(graph.neighbors("A"), ("B", "D", "P"))
        self.assertTrue(graph.observed("D", "A"))
        self.assertEqual({e.reads for e in graph.incident("D")}, {("u",)})
        self.assertEqual(graph.provenance["z"], graph.provenance["y"])
        self.assertEqual(graph.rejected, Counter())

    def test_exact_directed_roles(self):
        buyer = replace(EDGE, id="y", source="D", relation="framework_buyer_for")
        rows = (EDGE, buyer, replace(EDGE, id="z", source="D"),
                replace(EDGE, id="v", source="B", target="A"),
                replace(EDGE, id="w", relation="R"))
        graph = Graph(fixture(NODES + (Node("E", "Supplier", "E"),), rows, DAY))
        self.assertEqual(graph.neighbors("B"), ("A", "D"))
        self.assertEqual(tuple(graph.edges), ("x", "y"))
        self.assertEqual(graph.rejected, Counter(invalid_role=3, non_entity=1))

    def test_contrary_facts_preserved_alongside_support(self):
        nodes = NODES + (Node("X", "actor", "X"),)
        rows = (replace(EDGE, source="X", target="D", relation="delegated_decision_at"),
                replace(EDGE, id="y", source="D", target="X", relation="independent_clearance_for"))
        graph = Graph(fixture(nodes, rows[::-1], DAY))
        self.assertEqual(graph.incident("D"), rows)
        self.assertEqual(graph.degree("D"), 1)
        self.assertEqual(graph.rejected, Counter())
        self.assertEqual(set(graph.provenance), set(graph.edges))

    def test_retired_defaults_excluded(self):
        roles = ("comparable_price_anomaly", "price_explained", "scope_compatible",
                 "eligible_bid", "subcontract_permitted",
                 "subcontract_prohibited")
        rows = tuple(replace(EDGE, id=str(i), relation=r) for i, r in enumerate(roles))
        graph = Graph(fixture(NODES, rows, DAY))
        self.assertEqual(graph.rejected, Counter(invalid_role=len(roles)))
        self.assertFalse(graph.edges)

    def test_indirect_interest_directed_facts(self):
        nodes = tuple(Node(k, kind, k) for k, kind in zip(
            "ABCD", ("actor", "parent", "supplier", "buyer")))
        roles = (("A", "owns_shares_in", "B"), ("B", "decision_role_at", "D"),
                 ("B", "controls", "C"), ("D", "contracted_with", "C"),
                 ("D", "review_policy_for", "C"),
                 ("A", "delegated_decision_at", "D"),
                 ("D", "independent_clearance_for", "A"),
                 ("A", "decision_role_at", "D"))
        for source, relation, target in roles:
            with self.subTest(relation=relation):
                row = replace(EDGE, source=source, relation=relation, target=target)
                reverse = replace(row, id="y", source=target, target=source)
                graph = Graph(fixture(nodes, (row, reverse), DAY))
                self.assertEqual(graph.incident(target), (row,))
                self.assertEqual(graph.rejected, Counter(invalid_role=1))

        retired = (replace(EDGE, relation="equity_in"),
                   replace(EDGE, id="y", source="B", target="C", relation="equity_in"),
                   replace(EDGE, id="z", source="D", target="C", relation="reviews_contract_with"),
                   replace(EDGE, id="w", source="D", target="C",
                           relation="requires_indirect_interest_review_for"))
        self.assertEqual(Graph(fixture(nodes, retired, DAY)).rejected, Counter(invalid_role=4))

    def test_controller_declaration_replaces_defaults(self):
        nodes = (Node("A", "controller", "A"), Node("B", "supplier", "B"))
        rows = (replace(EDGE, relation="controls"),)
        roles = (Role("controller", "controls", "supplier"),)
        graph = Graph(replace(fixture(nodes, rows, DAY), roles=roles))
        self.assertEqual(graph.incident("A"), rows)
        self.assertEqual(graph.roles, roles)

    def test_diagnostic_roles(self):
        nodes = NODES + (Node("S", "supplier", "S"),)
        rows = (replace(EDGE, relation="awarded"),
                replace(EDGE, id="y", source="S", relation="unsuccessful"),
                replace(EDGE, id="z", relation="subcontract_to", target="S"))
        graph = Graph(fixture(nodes, rows, DAY))
        self.assertEqual(graph.neighbors("B"), ("A", "S"))
        self.assertEqual(graph.incident("A"), (rows[0], rows[2]))
        self.assertFalse(graph.rejected)

    def test_alias_taints_both_endpoints_before_traversal(self):
        nodes = NODES + (Node("S", "supplier", "S"),)
        for label in ("alias", "alias_of", "SAME-AS", "sameAs", "owl:sameAs", "aka"):
            rows = (EDGE, replace(EDGE, id="y", source="S"),
                    replace(EDGE, id="z", relation=label, target="S"))
            with self.subTest(label=label):
                graph = Graph(fixture(nodes, rows, DAY))
                self.assertEqual(tuple(graph.nodes), ("B", "C", "D"))
                self.assertFalse(graph.edges)
                self.assertTrue(graph.observed("A", "S"))
                self.assertEqual(graph.neighbors("B"), ())

    def test_unknown_availability_cannot_block_or_taint(self):
        for published in (None, "", "20000229", "2000-W09-2", "2000-03-01"):
            with self.subTest(published=published):
                row = replace(EDGE, id="z", relation="alias", target="C", published=published)
                graph = Graph(fixture(NODES, (EDGE, row), DAY))
                self.assertFalse(graph.observed("A", "C"))
                self.assertEqual(graph.neighbors("A"), ("B",))
                self.assertEqual(sum(graph.rejected.values()), 1)

    def test_source_kind_variants(self):
        for kind in ("file", "filings", "Disclosure", "sourceFile", "disclosure_record",
                     "Alias", "aliases", "alias_of", "PDF"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                Graph(Snapshot((), (), DAY, roles=(Role("X", "R", kind),)))
