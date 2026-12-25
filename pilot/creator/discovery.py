"""Bounded host-only diagnostics. No graph mutation, case selection or release."""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path

from .graph import Graph
from .schema import Candidate, Role, Snapshot

MAX_WITNESSES = 10_000
MAX_READS = 12
MIN_PEERS = 3
MAX_PROBES = 100_000


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(rows):
    h = sha256()
    for row in rows:
        h.update(packed(row) + b"\n")
    return h.hexdigest()


def _snapshot_rows(snapshot):
    yield snapshot.cutoff
    for records in (snapshot.roles, snapshot.nodes, snapshot.edges):
        yield len(records)
        for r in sorted(records, key=lambda r: getattr(r, "id", "") or packed(asdict(r))):
            yield asdict(r)
    for k, v in sorted(snapshot.provenance.items()):
        yield k, asdict(v)


def _code():
    root = Path(__file__).parent
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*.py")) if not p.name.startswith("test_")}


def _key(c):
    return c.source, c.relation, c.target


def _shorter(g, c):
    # Incidental presence is diagnostic. Role equivalence belongs to assess().
    frontier, visited = {c.source}, {c.source}
    for _ in range(len(c.path) - 1):
        following = set()
        for node in sorted(frontier):
            probes = g.degree(node)
            if g.stats["shortcut_probes"] + probes > MAX_PROBES:
                g.stats["shortcut_truncated"] += 1
                return "shortcut_limit"
            g.stats["shortcut_probes"] += probes
            following.update(g.neighbors(node))
        if c.target in following:
            g.stats["shorter_connections"] += 1
            return None
        frontier = following - visited
        visited.update(frontier)
    return None


def screen(g, c):
    """Validate a motif witness before scoring. Return rejection and read cost."""
    if (not isinstance(c, Candidate) or not all(type(t) is str and t.strip() == t and t
            for t in (*_key(c), c.motif)) or type(c.path) is not tuple
            or type(c.evidence) is not tuple or not 2 <= len(c.path) <= 4
            or len(c.evidence) > 64):
        return "invalid_witness", 0
    if c.source not in g.nodes or c.target not in g.nodes or c.source == c.target:
        return "invalid_endpoints", 0
    if Role(g.nodes[c.source].kind, c.relation, g.nodes[c.target].kind) not in g.roles:
        return "undeclared_proposal", 0
    if g.observed(c.source, c.target):
        return "observed_dyad", 0
    ids = c.path + c.evidence
    if any(type(k) is not str or k not in g.edges for k in ids) or len(set(ids)) != len(ids):
        return "invalid_evidence", 0
    at = c.source
    reached = {at}
    for k in c.path:
        edge = g.edges[k]
        if at not in (edge.source, edge.target):
            return "disconnected_path", 0
        at = edge.target if edge.source == at else edge.source
        if at in reached:
            return "cycle", 0
        reached.add(at)
    if at != c.target:
        return "wrong_target", 0
    for k in c.evidence:
        edge = g.edges[k]
        if not reached.intersection((edge.source, edge.target)):
            return "unrelated_evidence", 0
    units = {u for k in ids for u in g.edges[k].reads}
    if len(units) > MAX_READS:
        return "read_budget", len(units)
    return (_shorter(g, c) if len(c.path) > 2 else None), len(units)


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def vetoes(control, evaluation, assessment, cost):
    """Keep structural comparison, semantic contrast and evidence gates distinct."""
    score, base, n = control["score"], control["baseline"], control["n"]
    if not all(map(_number, (score, base))) or type(n) is not int or n < 0:
        raise ValueError("Invalid comparison")
    change, quality = evaluation["change"], evaluation["quality"]
    if not all(_number(v) and 0 <= v <= 1 for v in (change, quality)):
        raise ValueError("Invalid evaluation")
    reasons = set(evaluation["reasons"]) | set(assessment["missing"])
    if n < MIN_PEERS or control["supported"] is not True:
        reasons.add("insufficient_peers")
    elif score <= base:
        reasons.add("no_margin")
    if not change or not quality or cost < 2:
        reasons.add("unsupported_inference")
    before, after, removed = (set(assessment[k]) for k in ("before", "after", "removed"))
    if before != removed or not (after - before):
        reasons.add("no_reversible_increment")
    if not assessment["alternative"] or not assessment["discriminators"]:
        reasons.add("no_distinguishing_test")
    return reasons


def _summary(pool):
    summary = {"triples": len(pool), "peer_counts": dict(Counter(str(r["n"]) for r in pool.values())),
               "minimum_met": sum(r["n"] >= MIN_PEERS for r in pool.values())}
    for method in ("simple", "hub", "random", "score", "matched", "typed_two", "typed_three", "score_three"):
        vals = [r[method] for r in pool.values() if r[method] is not None]
        if not all(map(_number, vals)):
            raise ValueError("Non-finite control")
        summary[method] = {"n": len(vals), "unique": len(set(vals)),
                           "mean": math.fsum(vals) / len(vals) if vals else None,
                           "min": min(vals, default=None), "max": max(vals, default=None)}
    summary["simple_vs_graph"] = {
        "same_span": sum(r["ranks"]["simple"] == r["ranks"]["score"] for r in pool.values()),
        "above_peer_mean": sum(r["n"] >= MIN_PEERS and r["score"] > r["baseline"]
                               for r in pool.values())}
    return summary


def _rank(graph, entries):
    """Conservative lower bound, cheapest valid witness first.

    Credit another chain only for a separate contract, with fully disjoint
    premise pins and units and the same already-paid independent peer pair.
    This bounded greedy choice makes no maximum-coverage claim.
    """
    entries.sort(key=lambda item: (item[0], packed(asdict(item[1]))))
    _, first, ctrl, _, primary = entries[0]
    peers = set(primary["peer_ids"])
    used = {u for k in peers for u in graph.edges[k].reads}
    pins, contracts, steps = set(), set(), set()
    selected = []
    for _, c, _, ev, a in entries:
        if set(a["peer_ids"]) != peers:
            continue
        reach = a["reachability"]
        if reach["before"] != reach["removed"]:
            raise ValueError("Unrestored reachability")
        new = {p[-1] for p in reach["after"]["paths"]} - {
            p[-1] for p in reach["before"]["paths"]}
        keys = c.path + c.evidence
        docs = {graph.provenance[k].sha256 for k in keys}
        units = {u for k in keys for u in graph.edges[k].reads}
        if (not new or contracts & new or pins & docs or used & units
                or len(docs) != len(keys) or len(used | units) > MAX_READS):
            continue
        selected.append((c, ev, a))
        contracts.update(new)
        pins.update(docs)
        used.update(units)
        steps.update((graph.edges[k].source, graph.edges[k].relation, graph.edges[k].target)
                     for k in c.path)
    if not selected or selected[0][0] != first:
        raise ValueError("Unsupported evidence reached ranking")
    terms = dict(independent_premise_documents=len(pins), new_contracts=len(contracts),
                 useful_steps=len(steps), independent_witnesses=len(selected),
                 uncredited_witnesses=len(entries)-len(selected), reads=len(used),
                 matched_margin=ctrl["matched"])
    key = (-len(pins), -len(contracts), -len(steps), len(used), -ctrl["matched"],
           packed(asdict(first)))
    return key, terms, ctrl, selected


def discover(snapshot: Snapshot, *, limit=MAX_WITNESSES, top=20):
    """One bounded pass over motif witnesses, then score the deduplicated pool."""
    from .controls import ControlLimit, RULES, compare_pool
    from .evaluation import evaluate
    from .explanation import explain
    from .motifs import PATTERNS, assess, enumerate_candidates
    from .motifs.kernel import MAX_JOINS, MAX_PROPOSALS
    from .motifs._checks import MAX_INCIDENT, MAX_NEIGHBORS

    if type(limit) is not int or not 1 <= limit <= MAX_WITNESSES or type(top) is not int or not 1 <= top <= 20:
        raise ValueError("Invalid discovery bounds")
    g = Graph(snapshot)
    witnesses, representatives = [], {}
    rejects, motifs, veto, costs = Counter(), Counter(), Counter(), Counter()
    stream = sha256()
    for c in enumerate_candidates(g):
        stream.update(packed(asdict(c)) + b"\n")
        if g.stats["witnesses"] == limit:
            stream.update(b"truncated\n")
            g.stats["witness_truncated"] += 1
            continue
        g.stats["witnesses"] += 1
        reason, cost = screen(g, c)
        stream.update(packed([reason, cost]) + b"\n")
        if reason:
            rejects[reason] += 1
            continue
        motifs[c.motif] += 1
        witnesses.append((c, cost))
        representatives.setdefault(_key(c), c)
    truncated = any(v and ("truncat" in k or "limit" in k or k == "hub")
                    for k, v in g.stats.items())
    pool = {}
    if representatives and not truncated:
        try:
            pool = compare_pool(g, tuple(representatives.values()), seed=0)
        except ControlLimit as exc:
            truncated = True
            g.stats["control_truncated"] = 1
            g.stats["control_examined"] = exc.examined
            g.stats["control_probes"] = exc.probes
            g.stats["control_skipped"] = exc.skipped
    if not truncated and set(pool) != set(representatives):
        raise ValueError("Inconsistent opportunity pool")
    if pool:
        g.stats["control_probes"] = sum(row["probes"] for row in pool.values())
    best, contrasts, reachability = {}, Counter(), Counter()
    by_motif = {}
    outcomes = sha256()
    for c, cost in witnesses:
        k = _key(c)
        if truncated:
            veto["incomplete_search"] += 1
            continue
        ctrl = pool[k]
        evaluation = evaluate(g, c)
        assessment = evaluation.get("assessment") or assess(g, c)
        ids = set(c.path + c.evidence)
        for name in ("peer_ids", "supporting_ids", "counterevidence_ids"):
            ids.update(assessment.get(name, ()))
        ids.update(evaluation.get("diagnostics", {}).get("shorter_contract_ids", ()))
        for stage, state in assessment.get("reachability", {}).items():
            reachability[stage] += state["count"]
            ids.update(i for path in state["paths"] for i in path if i != "@virtual")
        cost = len({u for edge_id in ids for u in g.edges[edge_id].reads})
        group = by_motif.setdefault(c.motif, Counter())
        group["witnesses"] += 1
        group["reads_" + str(cost)] += 1
        group["digest_count_" + str(len({g.provenance[k].sha256 for k in ids}))] += 1
        diagnostics = evaluation.get("diagnostics", {})
        group["shorter_contract"] += bool(diagnostics.get("shorter_contract_ids"))
        group["shared_notice"] += bool(diagnostics.get("shared_notice"))
        costs[str(cost)] += 1
        contrasts["assessed"] += 1
        contrasts["increment"] += bool(set(assessment["after"]) - set(assessment["before"]))
        contrasts["restored"] += set(assessment["removed"]) == set(assessment["before"])
        contrasts["zero_common_three_hop"] += len(c.path) >= 3 and ctrl["simple"] == 0
        reasons = vetoes(ctrl, evaluation, assessment, cost)
        if any(reason.endswith("_limit") for reason in reasons):
            g.stats["assessment_truncated"] += 1
        if cost > MAX_READS:
            reasons.add("read_budget")
        if not reasons:
            contrasts["supported"] += 1
        outcomes.update(packed([asdict(c), ctrl, assessment, evaluation, sorted(reasons)]) + b"\n")
        if reasons:
            veto.update(reasons)
            g.stats["vetoed_witnesses"] += 1
            continue
        best.setdefault(k, []).append((cost, c, ctrl, evaluation, assessment))
    if g.stats.get("assessment_truncated") or any(
            value and "truncat" in key for key, value in g.stats.items()):
        truncated = True
        best.clear()
    ranked = []
    ordered = sorted((_rank(g, entries) for entries in best.values()), key=lambda row: row[0])
    for _, terms, ctrl, selected in ordered[:top]:
        proofs = [explain(g, c, controls=ctrl, evaluation=ev, assessment=a)
                  for c, ev, a in selected]
        c = selected[0][0]
        ranked.append({"candidate": asdict(c), "depth": len(c.path), "reads": terms["reads"],
                       "rank_terms": terms, "explanation": proofs[0], "corroboration": proofs[1:]})
    variation = {name: len({terms[name] for _, terms, _, _ in ordered})
                 for name in ("independent_premise_documents", "new_contracts",
                              "useful_steps", "reads", "matched_margin")}
    first_difference = next((name for name, n in variation.items() if n > 1),
                            "canonical_candidate" if len(ordered) > 1 else None)
    counts = dict(raw_nodes=len(snapshot.nodes), raw_edges=len(snapshot.edges), nodes=len(g.nodes),
                  active_edges=len(g.edges), distinct_pairs=sum(g.degree(k) for k in g.nodes)//2,
                  degree_histogram=dict(Counter(str(g.degree(k)) for k in g.nodes)),
                  node_types=dict(Counter(n.kind for n in g.nodes.values())),
                  edge_types=dict(Counter(e.relation for e in g.edges.values())),
                  source_units=len({u for e in g.edges.values() for u in e.reads}),
                  witnesses=len(witnesses), triples=len(representatives), alternate_witnesses=len(witnesses)-len(representatives),
                  eligible=len(best), returned=len(ranked))
    geometry = Counter()
    for c in representatives.values():
        if c.motif == "indirect_interest":
            pair = [g.degree(g.edges[k].target) for k in c.path[:2]]
            geometry[tuple(pair)] += 1
    baselines = {}
    for i, name in enumerate(("parent", "supplier")):
        buckets = Counter()
        for pair, n in geometry.items():
            buckets[pair[i]] += n
        baselines[name] = {"degree_counts": {str(k): v for k, v in sorted(buckets.items())},
                           "minimum_degree_ties": buckets[min(buckets)] if buckets else 0}
    return dict(rank_variation=variation, first_discriminating_term=first_difference,
                by_motif={k: dict(v) for k, v in by_motif.items()},
                intermediate_baselines=baselines, scope="Private structural diagnostics only. No selection or inference of conduct.",
                cutoff=g.cutoff, counts=counts, graph_rejections=dict(g.rejected),
                structural_rejections=dict(rejects), vetoes=dict(veto), work=dict(g.stats),
                truncated=truncated, contrasts=dict(contrasts), reachability=dict(reachability),
                output_limited=len(best) > top, motifs=dict(motifs), distinct_reads=dict(costs),
                comparisons=_summary(pool), ranked=ranked,
                replay=dict(snapshot_sha256=_digest(_snapshot_rows(snapshot)), code=_code(),
                            witnesses_sha256=stream.hexdigest(), decisions_sha256=outcomes.hexdigest(), limit=limit, top=top,
                            patterns=[asdict(r) for r in PATTERNS],
                            max_joins=MAX_JOINS, max_proposals=MAX_PROPOSALS,
                            max_neighbors=MAX_NEIGHBORS, max_incident=MAX_INCIDENT,
                            seed=0, roles=[asdict(r) for r in g.roles], control_rules=RULES,
                            ranking=["independent premise documents desc", "new contracts desc",
                                     "useful steps desc", "reads asc", "matched margin desc",
                                     "canonical candidate asc"],
                            minimum_peers=MIN_PEERS, maximum_reads=MAX_READS,
                            maximum_shortcut_probes=MAX_PROBES))


def withholding(snapshot, relation):
    """Predeclare one relation. The blinded evaluator masks before indexing."""
    from functools import partial
    from .controls import compare_pool
    from .evaluation import blind, opportunities

    result = blind(snapshot, Graph, partial(opportunities, relation=relation),
                   compare_pool, frozenset({relation}))
    audit = result["audit"]
    overall = result.get("overall", {})
    size = overall.get("total_candidates", 0)
    reason = result["status"]
    # Generation counts remain valid even when there is no matched comparison.
    # A second generated dyad may itself be a withheld observation.
    if reason == "complete":
        if not size:
            reason = "infeasible_shared_source" if audit["co_source_rows"] else "empty_pool"
        elif overall["recovered"] <= 0:
            reason = "target_not_recovered"
        elif size < 2 or audit["paired_targets"] <= 0 or not any(
                row["status"] == "paired" and row["competitors"] > 0
                for row in result["matched"]):
            reason = "no_matched_competitor"
    return dict(relation=relation, performance_available=reason == "complete", support_status=reason,
                snapshot_sha256=_digest(_snapshot_rows(snapshot)), **result)
