"""Inert tests with the actual shared graph and scorer. No source loader."""
from dataclasses import replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from pilot.creator.graph import Graph
from pilot.creator.schema import Edge, Node, Provenance, Snapshot
from pilot.creator.controls import compare_pool
from pilot.creator.evaluation import blind, opportunities
from pilot.creator.evaluation.holdout import _prepare

DAY = "2000-01-02"
ROLE = "framework_supplier_of"
KEYS = frozenset({ROLE})


def row(a, b, tag, unit=None):
    return Edge(tag, a, ROLE, b, DAY, DAY, DAY, (unit or tag,))


def snap(rows):
    keys = sorted({n for e in rows for n in (e.source, e.target)})
    return Snapshot(tuple(Node(n, "lot" if n.startswith("L") else "supplier", n)
                          for n in keys), tuple(rows), DAY, {
        e.id: Provenance(sha256(e.id.encode()).hexdigest(), "/" + e.id) for e in rows})


def square(i):
    return [row(a+i, "L"+b+i, a+b+i) for a,b in ("ax","ay","bx","by")]


def run(raw, generate=opportunities, scorer=compare_pool, **kw):
    return blind(raw, Graph, generate, scorer, KEYS, **kw)


class Blinding(TestCase):
    def test_salt_replay_and_masks(self):
        edges = square("0")
        original = snap(edges)
        masked, targets, _ = _prepare(original, KEYS, 1)
        self.assertEqual(len(masked.edges), 3)
        a, _, b = targets[0]
        alias = row(a,b,"copy")
        reverse = row(b,a,"reverse","shared")
        extra = [alias, reverse, row("c","Lz","u","shared"),row("c","Lz","v","next"),
                 row("d","Lw","w","next"), replace(row("k","Lp","future"),published="2000-01-03")]
        # Duplicates cannot influence sampling. Restrict extra chain to another role.
        extra[2:5] = [replace(e,relation="awarded") for e in extra[2:5]]
        source = snap(list(reversed(edges+extra)))
        clean, chosen, audit = _prepare(source, KEYS, 1)
        self.assertEqual(targets, chosen)
        self.assertEqual(clean, masked)
        self.assertEqual(audit["closure_rows"], 6)
        self.assertEqual(audit["excluded"]["future_publication"], 1)
        def check(graph, candidates):
            self.assertEqual(set(graph.provenance), set(masked.provenance))
            self.assertFalse(graph.observed(a,b))
            self.assertEqual(graph.degree(a),1)
            self.assertEqual(graph.degree(b),1)
            return compare_pool(graph,candidates)
        result = run(source, scorer=check)
        self.assertEqual(result["overall"], run(original)["overall"])
        self.assertEqual(result["overall"]["recovered"],1)
        self.assertEqual(result["matched"][0]["status"],"unmatched")
        self.assertEqual(result["overall"]["methods"]["matched"]["unscored_targets"],1)

    def test_collapsed_and_disconnected(self):
        guard = Mock(side_effect=AssertionError)
        one = snap([replace(e,reads=("same",)) for e in square("0")])
        r = run(one, guard, guard, holdouts=2)
        self.assertEqual(r["status"],"infeasible_shared_source")
        self.assertEqual(r["audit"]["selected"],2)
        self.assertEqual(r["audit"]["closure_rows"],4)
        sparse = snap([row("p","Lq","p"),row("r","Ls","r")])
        result = run(sparse, scorer=guard)
        self.assertEqual(result["overall"]["missing"],1)
        self.assertEqual(result["overall"]["total_candidates"],0)
        self.assertEqual(run(snap([]), guard, guard)["status"],"no_eligible_target")
        guard.assert_not_called()

    def test_pool_order_matches_and_cap(self):
        rows = square("0")+square("1")
        r = run(snap(rows))
        self.assertEqual(r, run(snap(rows[::-1])))
        def duplicate(g):
            for item in opportunities(g):
                yield item
                yield item
        self.assertEqual(run(snap(rows),duplicate)["overall"],r["overall"])
        capped = run(snap(rows),duplicate,Mock(side_effect=AssertionError),limit=1)
        self.assertEqual(capped["status"],"truncated")
        self.assertNotIn("overall",capped)

    def test_invalid_inputs_and_aliases(self):
        raw = snap(square("1"))
        for changed in (replace(raw, provenance={}),replace(raw,edges=raw.edges*2),
                        replace(raw,edges=(replace(raw.edges[0],end=None),)+raw.edges[1:])):
            with self.assertRaises(ValueError):
                run(changed)
        ambiguous = replace(raw,nodes=raw.nodes+(replace(raw.nodes[0],id="alias"),))
        self.assertEqual(run(ambiguous)["audit"]["excluded"]["ambiguous_identity"],2)

    def test_hub_refusal(self):
        rows = [row(str(i),"La",str(i)) for i in range(70)]
        rows += [row(str(i),"Lb","b"+str(i)) for i in range(70)]
        result = run(snap(rows),scorer=Mock(side_effect=AssertionError))
        self.assertEqual(result["status"],"truncated")
        self.assertGreater(result["audit"]["work"]["blind_degree_skipped_walks"],0)

    def test_invalid_score_outputs(self):
        for bad in ("missing","extra","nan","column","null"):
            def scorer(g, cs):
                rows = compare_pool(g,cs)
                item = next(iter(rows.values()))
                if bad=="missing":
                    return {}
                if bad=="extra":
                    rows["unexpected"] = {}
                if bad=="nan":
                    item["hub"] = float("nan")
                if bad=="column":
                    del item["simple"]
                if bad=="null":
                    item["random"] = None
                return rows
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                run(snap(square("0")),scorer=scorer)

    def test_source_digest_closure_and_cap_count(self):
        raw = snap(square("0"))
        raw = replace(raw,provenance={k:replace(v,sha256="d"*64) for k,v in raw.provenance.items()})
        self.assertEqual(run(raw)["status"],"infeasible_shared_source")
        result = run(snap([e for i in range(10) for e in square(str(i))[:-1]]),limit=1)
        self.assertEqual(result["status"],"truncated")
        self.assertEqual(result["audit"]["work"]["blind_unvisited_walks"],7)

    def test_adapter_and_incomplete_scorer(self):
        from pilot.creator.controls import scores, ControlLimit

        data = snap(square("0"))
        self.assertEqual(run(data), run(data, scorer=scores))
        for skipped, prefix in ((None, None), (1, 0)):
            interrupted = Mock(side_effect=ControlLimit("cap", 1, 10, skipped))
            result = run(data, scorer=interrupted)
            self.assertEqual(result["status"], "truncated")
            self.assertEqual(result["audit"]["scorer_examined"], 1)
            self.assertEqual(result["audit"]["scored_prefix"], prefix)
            self.assertNotIn("overall", result)

    def test_public_bridges_never_become_features(self):
        base = snap(square("0"))
        masked, _, _ = _prepare(base, KEYS, 1)
        hidden = next(e for e in base.edges if e not in masked.edges)
        kept = masked.edges[0]
        for ambiguous in (False, True):
            for by_digest in (False, True):
                with self.subTest(ambiguous=ambiguous, by_digest=by_digest):
                    left = row("other", "Lother" if ambiguous else "other", "left")
                    right = replace(left, id="right", source="alias" if ambiguous else "other")
                    left = replace(left, reads=hidden.reads)
                    right = replace(right, reads=("different",) if by_digest else kept.reads)
                    raw = snap([*base.edges, left, right])
                    if ambiguous:
                        raw = replace(raw, nodes=tuple(
                            replace(n, canonical="other") if n.id=="alias" else n for n in raw.nodes))
                    if by_digest:
                        raw.provenance["right"] = raw.provenance[kept.id]
                    reduced, _, audit = _prepare(raw, KEYS, 1)
                    self.assertEqual(audit["closure_rows"], 4)
                    self.assertEqual(len(reduced.edges), 2)
                    self.assertNotIn(kept.id, reduced.provenance)
                    self.assertEqual(run(raw)["status"], "infeasible_shared_source")

    def test_shared_collapse_even_when_sampling_every_dyad(self):
        rows = square("0")
        shared = snap([replace(e,reads=("shared",)) for e in rows])
        for count in (1, 4):
            result = run(shared, holdouts=count)
            self.assertEqual(result["status"], "infeasible_shared_source")
            self.assertTrue(result["audit"]["shared_source"])
        separate = run(snap(rows), holdouts=4)
        self.assertEqual(separate["status"], "empty_after_mask")
        self.assertFalse(separate["audit"]["shared_source"])

    def test_collateral_positive_is_not_a_hard_comparator(self):
        rows = [replace(e, reads=("paired",)) if e.id in ("ax1", "ax0") else e
                for e in square("0") + square("1")]
        def score(graph, candidates):
            self.assertEqual(len(candidates), 2)
            return compare_pool(graph, candidates)
        result = run(snap(rows), scorer=score)
        self.assertEqual(result["overall"]["recovered"], 1)
        self.assertEqual(result["overall"]["total_candidates"], 2)
        self.assertEqual(result["audit"]["closure_pairs"], 2)
        self.assertEqual(result["audit"]["paired_targets"], 0)
        self.assertEqual(result["matched"], [
            dict(status="unmatched", competitors=0, ranks=None)])

    def test_shared_layer_collapse_with_unrelated_evidence(self):
        rows = [replace(e, reads=("shared",)) for e in square("0")]
        rows.append(replace(row("r","Ls","independent"), relation="awarded"))
        result = run(snap(rows), scorer=Mock(side_effect=AssertionError))
        self.assertEqual(result["status"], "infeasible_shared_source")
        self.assertEqual(result["audit"]["retained_rows"], 1)
        self.assertEqual(result["audit"]["generated"], 0)
        self.assertNotIn("overall", result)
