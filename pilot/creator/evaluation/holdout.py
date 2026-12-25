"""Private, bounded retrospective controls. No source access or search entry point."""
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date
import hashlib
from heapq import nsmallest
import json

from .ranks import summarize


METHODS = ("simple", "hub", "random", "graph", "matched")


def _closure(public, pairs, provenance, nodes, active):
    """Flood every public disclosure, including rows ineligible as features."""
    def dyad(a, b):
        return _pair(nodes[a].canonical, nodes[b].canonical)

    def links(edge):
        yield dyad(edge.source, edge.target)
        yield (provenance[edge.id].sha256,)
        yield from edge.reads

    groups = defaultdict(list)
    for edge in public:
        for link in links(edge):
            groups[link].append(edge)
    active_ids = {e.id for e in active}
    hidden = set()
    shared = False
    for a, b in pairs:
        # Each group is consumed once, even when multiple selected dyads
        # belong to the same disclosure component.
        todo = [dyad(a, b)]
        component = set()
        while todo:
            for edge in groups.pop(todo.pop(), ()):
                if edge.id in hidden:
                    continue
                hidden.add(edge.id)
                todo.extend(links(edge))
                if edge.id in active_ids:
                    component.add(dyad(edge.source, edge.target))
        shared |= len(component) > 1
    return hidden, shared


def _valid(value):
    return type(value) is str and bool(value) and value == value.strip()


def _day(value):
    try:
        return _valid(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _priority(key):
    return hashlib.sha256(json.dumps(["holdout-v1", *key]).encode()).digest(), key


def _pair(a, b):
    return (a, b) if a < b else (b, a)


def _prepare(snapshot, relations, holdouts, *, withheld=None):
    """Select only on raw identity, relation, public availability and interval."""
    if len(snapshot.nodes) > 100_000 or len(snapshot.edges) > 500_000:
        raise ValueError("snapshot exceeds control limits")
    if not _day(snapshot.cutoff):
        raise ValueError("invalid cutoff")
    if not isinstance(relations, frozenset) or not relations or not all(map(_valid, relations)):
        raise ValueError("predeclare relations")
    if type(holdouts) is not int or not 1 <= holdouts <= 100:
        raise ValueError("invalid holdout bound")
    from ..graph import _roles, _check_provenance
    from ..schema import Role, Snapshot
    if type(snapshot) is not Snapshot:
        raise ValueError("expected raw snapshot")
    roles = set(_roles(snapshot.roles))
    nodes = {n.id: n for n in snapshot.nodes}
    if len(nodes) != len(snapshot.nodes) or any(
        not all(map(_valid, (n.id, n.canonical, n.kind))) for n in nodes.values()
    ):
        raise ValueError("unresolved endpoint")
    aliases = Counter(n.canonical for n in nodes.values())
    if set(snapshot.provenance) != {e.id for e in snapshot.edges}:
        raise ValueError("missing or orphan provenance")
    active, eligible, seen, inactive = [], set(), set(), []
    public = []
    incidences = 0
    rejected = Counter()
    cutoff = snapshot.cutoff
    for e in snapshot.edges:
        if e.id in seen or not _valid(e.id) or not _valid(e.relation):
            raise ValueError("invalid or duplicate edge")
        seen.add(e.id)
        if e.source not in nodes or e.target not in nodes:
            raise ValueError("unknown endpoint")
        a, b = nodes[e.source].canonical, nodes[e.target].canonical
        pin = snapshot.provenance[e.id]
        _check_provenance(e, pin)
        incidences += len(e.reads)
        if incidences > 1_000_000:
            raise ValueError("read incidence limit")
        if not isinstance(e.reads, tuple) or not e.reads or not all(map(_valid, e.reads)) or len(set(e.reads)) != len(e.reads):
            raise ValueError("invalid source units")
        if not _day(e.published):
            raise ValueError("unknown availability")
        elif e.published > cutoff:
            rejected["future_publication"] += 1
            continue
        public.append(e)
        if e.relation.casefold() in {"alias", "same_as", "sameas"}:
            raise ValueError("resolve identity aliases before withholding")
        elif a == b:
            rejected["self"] += 1
        elif not _day(e.start) or (
            e.end is not None and (not _day(e.end) or e.end < e.start)
        ):
            raise ValueError("invalid time")
        elif e.end is None and not _valid(getattr(snapshot.provenance.get(e.id), "open_evidence", None)):
            raise ValueError("unknown end")
        elif aliases[a] > 1 or aliases[b] > 1:
            rejected["ambiguous_identity"] += 1
        elif e.start > cutoff or (e.end is not None and e.end < cutoff):
            rejected["outside_cutoff"] += 1
            inactive.append(e)
        elif Role(nodes[e.source].kind, e.relation, nodes[e.target].kind) not in roles:
            # Invalid encodings still participate in disclosure closure and blocking.
            rejected["invalid_role"] += 1
            inactive.append(e)
        else:
            active.append(e)
            if e.relation in relations:
                eligible.add((e.source, e.relation, e.target))
    targets = nsmallest(holdouts, eligible, key=lambda key: _priority(
        (nodes[key[0]].canonical, key[1], nodes[key[2]].canonical)))
    pairs = {_pair(s, t) for s, _, t in targets}
    hidden = [e for e in active if _pair(e.source, e.target) in pairs]
    removed, shared = _closure(public, pairs, snapshot.provenance, nodes, active)
    # Host-only exclusion set. Never pass labels to graph, generator or scorer.
    if withheld is not None:
        withheld.update(_pair(e.source, e.target) for e in public if e.id in removed)
    kept = [e for e in active if e.id not in removed]
    # Retain public inactive blockers but never as features or as target labels.
    retained = tuple(sorted(kept + [e for e in inactive if e.id not in removed], key=lambda e: e.id))
    endpoints = {i for e in retained for i in (e.source, e.target)}
    masked = replace(snapshot, nodes=tuple(nodes[i] for i in sorted(endpoints)),
                     edges=retained, provenance={e.id: snapshot.provenance[e.id] for e in retained})
    audit = dict(input_rows=len(seen), excluded=dict(rejected), active_rows=len(active),
                 eligible_triples=len(eligible), requested_holdouts=holdouts, selected=len(targets),
                 shared_source=shared, withheld_pairs=len(pairs), withheld_rows=len(hidden), closure_rows=len(removed),
                 co_source_rows=len(active) - len(hidden) - len(kept), retained_rows=len(kept))
    return masked, targets, audit


def _profiles(graph):
    # Match controls.compare_pool: exact ordered, directed unique typed degrees.
    ids, profiles = {}, {}
    for i, node in graph.nodes.items():
        roles = defaultdict(set)
        for e in graph.incident(i):
            other = e.target if i == e.source else e.source
            roles[i == e.source, e.relation, graph.nodes[other].kind].add(other)
        profile = (node.kind, graph.degree(i), tuple(sorted((r, len(v)) for r, v in roles.items())))
        profiles[i] = ids.setdefault(profile, len(ids))
    return profiles


def blind(snapshot, make_graph, opportunities, score, relations, *, holdouts=1, limit=10_000):
    """Only trusted constructors and pure scorers using the supplied masked inputs."""
    if type(limit) is not int or not 1 <= limit <= 10_000:
        raise ValueError("invalid opportunity bound")
    hidden_pairs = set()
    masked, targets, audit = _prepare(snapshot, relations, holdouts, withheld=hidden_pairs)
    audit["closure_pairs"] = len(hidden_pairs)
    if not targets:
        return dict(status="no_eligible_target", audit=audit)
    if not audit["retained_rows"]:
        return dict(status="infeasible_shared_source" if audit["shared_source"] else "empty_after_mask",
                    audit=audit)
    graph = make_graph(masked)
    if (len(graph.edges) != audit["retained_rows"] or
            any(_pair(s,t) in graph.blocked_pairs for s, _, t in targets)):
        raise ValueError("masked snapshot and feature graph disagree")
    pool = {}
    audit["examined"] = 0
    audit["work"] = {}
    for c in opportunities(graph):
        audit["examined"] += 1
        if audit["examined"] > limit:
            audit["work"] = dict(graph.stats)
            audit["truncated_at"] = "proposal_cap"
            work = audit["work"]
            if "blind_possible_walks" in work:
                work["blind_unvisited_walks"] = (work["blind_possible_walks"]
                    - work.get("blind_degree_skipped_walks", 0) - work["blind_walks"])
            audit["generated_prefix"] = len(pool)
            return dict(status="truncated", audit=audit)
        key = c.source, c.relation, c.target
        if c.relation not in relations:
            continue
        if (c.source == c.target or c.source not in graph.nodes or c.target not in graph.nodes
                or _pair(c.source, c.target) in graph.blocked_pairs):
            raise ValueError("ineligible opportunity")
        if any(i not in graph.edges for i in (*c.path, *c.evidence)):
            raise ValueError("opportunity outside masked evidence")
        prev = pool.get(key)
        if prev is None or (c.motif, c.path, c.evidence) < (prev.motif, prev.path, prev.evidence):
            pool[key] = c
    audit["work"] = dict(graph.stats)
    if any(v for k,v in graph.stats.items() if "truncat" in k or "limit" in k or k == "hub"):
        return dict(status="truncated", audit=audit)
    ordered = sorted(pool)
    audit["pool_sha256"] = hashlib.sha256(json.dumps(ordered).encode()).hexdigest()
    audit["generated"] = len(ordered)
    if not ordered and audit["shared_source"]:
        return dict(status="infeasible_shared_source", audit=audit)
    strata = defaultdict(list)
    profiles = _profiles(graph)
    scores = {method: {} for method in METHODS}
    try:
        rows = score(graph, tuple(pool[k] for k in ordered)) if ordered else {}
    except ValueError as exc:
        if not all(hasattr(exc, k) for k in ("examined", "skipped", "probes")):
            raise
        audit.update(truncated_at="scorer", scorer_examined=exc.examined,
                     scored_prefix=None if exc.skipped is None else exc.examined - exc.skipped,
                     probes=exc.probes, skipped=exc.skipped)
        return dict(status="truncated", audit=audit)
    audit["scorer_probes"] = sum(row.get("probes", 0) for row in rows.values())
    if set(rows) != set(ordered):
        raise ValueError("scoring universe changed")
    for key in ordered:
        strata[profiles[key[0]], key[1], profiles[key[2]]].append(key)
        for method in METHODS:
            name = "score" if method == "graph" and "score" in rows[key] else method
            if name not in rows[key] or (rows[key][name] is None and method != "matched"):
                raise ValueError("missing score column")
            scores[method][key] = rows[key][name]
    overall = summarize(ordered, targets, scores)
    matched = []
    for key in targets:
        if key not in pool:
            matched.append(dict(status="miss"))
            continue
        peers = strata[profiles[key[0]], key[1], profiles[key[2]]]
        group = [p for p in peers if p == key or _pair(p[0],p[2]) not in hidden_pairs]
        matched.append(dict(status="paired" if len(group) > 1 else "unmatched",
                            competitors=len(group)-1,
                            ranks=summarize(group, [key], {
                                name: {p: values[p] for p in group} for name, values in scores.items()
                            }) if len(group) > 1 else None))
    audit["paired_targets"] = sum(m["status"] == "paired" for m in matched)
    return dict(status="complete", audit=audit, overall=overall, matched=matched)
