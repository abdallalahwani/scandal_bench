"""Private typed procurement inquiries. Never modifies source facts or adjacency."""
from collections.abc import Iterator
from functools import lru_cache

from ..schema import Candidate, Role
from ._checks import distinct, exclusion, linked, visible
from .kernel import Pattern, Step, matches

AUTHORITY = "decision_role_at"
POLICY = "review_policy_for"
CONTRACT = "contracted_with"
MEMBER = "framework_supplier_of"
INDIRECT = Pattern("indirect_interest", ("actor", "parent", "supplier", "buyer"),
                   (Step("owns_shares_in"), Step("controls"), Step(CONTRACT, False)),
                   AUTHORITY)
CONTROL = Pattern("framework_control", ("parent", "supplier", "lot", "buyer"),
                  (Step("controls"), Step(MEMBER), Step("framework_buyer_for", False)),
                  AUTHORITY)
OVERLAP = Pattern("framework_overlap", ("supplier", "lot", "supplier"),
                  (Step(MEMBER), Step(MEMBER, False)), "subcontract_to")
COMPETITION = Pattern("competition", OVERLAP.kinds,
                      (Step("awarded"), Step("unsuccessful", False)), "subcontract_to")
PATTERNS = (INDIRECT, CONTROL, OVERLAP, COMPETITION)


def _rows(graph, a, relation, b):
    return tuple(e for e in graph.incident(a)
                 if (e.source, e.relation, e.target) == (a, relation, b))


def _make(graph, rule, a, b, path):
    evidence = ()
    if rule == INDIRECT:
        supplier = graph.edges[path[-1]].target
        evidence = tuple(e.id for e in _rows(graph, b, POLICY, supplier)[:1])
    return Candidate(a, rule.proposed, b, path, evidence, rule.name)


def enumerate_candidates(graph) -> Iterator[Candidate]:
    """Yield all path witnesses. Scoring alone collapses repeated triples."""
    for match in matches(graph, PATTERNS, require_role=True):
        yield _make(graph, *match)


def _validate(graph, c):
    rule = next((p for p in PATTERNS if p.name == c.motif), None)
    if rule is None or len(c.path) != len(rule.steps):
        raise ValueError("Unsupported pattern")
    nodes = [c.source]
    for key, step in zip(c.path, rule.steps):
        row = graph.edges.get(key)
        if not row or row.relation != step.relation or not visible(row, graph.cutoff):
            raise ValueError("Invalid path role or time")
        src, dst = (row.source, row.target) if step.forward else (row.target, row.source)
        if nodes[-1] != src:
            raise ValueError("Incorrect path direction")
        nodes.append(dst)
    if (nodes[-1] != c.target or not distinct(graph, *nodes)
            or tuple(graph.nodes[k].kind for k in nodes) != rule.kinds
            or any(exclusion(graph, k) for k in nodes)
            or Role(rule.kinds[0], c.relation, rule.kinds[-1]) not in graph.roles
            or linked(graph, c.source, c.target)
            or c != _make(graph, rule, c.source, c.target, c.path)):
        raise ValueError("Ineligible endpoints, evidence or relation")
    return rule


@lru_cache(maxsize=1)
def _peers(graph):
    """Bounded role index for an immutable host graph."""
    peers = []
    count = 0
    for row in graph.edges.values():
        if (row.relation == AUTHORITY and graph.nodes[row.source].kind == "actor"
                and graph.nodes[row.target].kind == "buyer"):
            count += 1
            if count <= 256:
                peers.append(row)
    return count, tuple(peers)


def _independence(graph, c, missing):
    units, pins = set(), set()
    for key in c.path + c.evidence:
        row, digest = graph.edges[key], graph.provenance[key].sha256
        if units.intersection(row.reads) or digest in pins:
            missing.append("dependent_evidence")
            return ()
        units.update(row.reads)
        pins.add(digest)
    count, candidates = _peers(graph)
    graph.stats["motif_peer_rows"] = count
    if count > 256:
        graph.stats["motif_peer_rows_excluded"] = count
        missing.append("peer_index_limit")
        return ()
    budget = 12 - len(units)
    if budget < 2:
        missing.append("read_budget")
        return ()

    # A candidate conflicts with all prior rows sharing any one attribute.
    # Bit i is row i, at most 256 bits per mask. Keep every usable prefix
    # member, so a costly or overlapping early row cannot crowd out a pair.
    used = {}
    fits = [0] * (budget + 1)
    for i, row in enumerate(candidates):
        digest = graph.provenance[row.id].sha256
        cost = len(row.reads)
        if (cost >= budget or row.source == c.source or row.target == c.target
                or digest in pins or units.intersection(row.reads)
                or exclusion(graph, row.source) or exclusion(graph, row.target)):
            continue
        attrs = (("actor", row.source), ("buyer", row.target), ("pin", digest),
                 *(("unit", unit) for unit in row.reads))
        available = fits[budget - cost]
        for attr in attrs:
            mask = used.get(attr, 0)
            available &= ~mask
            used[attr] = mask | (1 << i)
        if available:
            first = (available & -available).bit_length() - 1
            return candidates[first].id, row.id
        for capacity in range(cost, budget + 1):
            fits[capacity] |= 1 << i
    missing.append("insufficient_role_peers")
    return ()


def _authority(graph, actor, supplier):
    """Bounded reverse lookup from supplier. One witness per existing buyer."""
    paths = {}
    for row in graph.incident(actor):
        if (row.source == actor and row.relation in (AUTHORITY, "delegated_decision_at")
                and graph.nodes[row.target].kind == "buyer"):
            paths.setdefault(row.target, row.id)
    contracts = {}
    for row in graph.incident(supplier):
        if row.relation == CONTRACT and row.target == supplier:
            contracts.setdefault(row.source, row.id)
    return paths, contracts


def _reach(graph, c, roles, contracts):
    # Re-evaluate both directed routes with the same observed ownership chain.
    equity, control, contract = (graph.edges[k] for k in c.path)
    paths = ()
    if (equity.source == c.source and equity.target == control.source
            and control.target == contract.target):
        paths = tuple((role, contracts[buyer]) for buyer, role in sorted(roles.items())
                      if buyer in contracts)
    return {"count": len(paths), "paths": paths}


def _indirect(graph, c):
    missing, contrary = [], []
    equity, control, contract = (graph.edges[k] for k in c.path)
    supplier = control.target
    # A discarded malformed observation could conceal a second contract
    # or another authority path. Rejection counters lack endpoint scope.
    if any(v and k not in ("future", "expired") for k, v in graph.rejected.items()):
        missing.append("unresolved_observations")
    if not c.evidence:
        missing.append("review_policy_for")
    if any(graph.edges[k].start >= graph.cutoff for k in c.path[:2] + c.evidence):
        missing.append("no_prior_interest_or_policy")
    if "@virtual" in graph.edges:
        missing.append("reserved_witness_id")
    # Different active contracts or multiple versions are not silently merged.
    for key in c.path + c.evidence:
        edge = graph.edges[key]
        others = _rows(graph, edge.source, edge.relation, edge.target)
        if len(others) != 1:
            missing.append("ambiguous_active_fact")
            contrary.extend(e.id for e in others if e.id != key)
    peers = _independence(graph, c, missing)
    base, contracts = _authority(graph, equity.source, supplier)
    overlay = {**base, c.target: "@virtual"}
    restored = overlay.copy()
    del restored[c.target]
    reach = {k: _reach(graph, c, view, contracts)
             for k, view in (("before", base), ("after", overlay), ("removed", restored))}
    if reach["before"]["count"]:
        missing.append("equivalent_supplier_authority")
        contrary.extend(key for path in reach["before"]["paths"] for key in path)
    if (reach["removed"] != reach["before"]
            or reach["after"]["paths"] != (("@virtual", contract.id),)):
        missing.append("not_unique_increment")
    def inquiry(view):
        codes = ("check_contract_review",)
        if not missing and view["count"]:
            codes += ("review_indirect_interest",)
        return codes
    return {
        **{stage: inquiry(view) for stage, view in reach.items()},
        "reachability": reach, "missing": tuple(dict.fromkeys(missing)),
        "peer_ids": peers, "counterevidence_ids": tuple(dict.fromkeys(contrary)),
        "alternative": "Ordinary portfolio holding with disclosed interests and independent review.",
        "discriminators": ("current decision mandate and contract scope",
                           "dated register, recusal and independent clearance",
                           "effective ownership terms and policy exceptions"),
    }


def assess(graph, candidate) -> dict:
    """A new question about an active contract only, never a finding of bias."""
    rule = _validate(graph, candidate)
    # Intersection is bounded by the observation horizon, including open ends.
    facts = [graph.edges[k] for k in candidate.path + candidate.evidence]
    interval = (max(e.start for e in facts), min([graph.cutoff] + [e.end for e in facts if e.end]))
    if rule == INDIRECT:
        return dict(_indirect(graph, candidate), interval=interval)
    contrary = ()
    supporting = ()
    if rule == CONTROL:
        missing = ("framework_only", "decision_capacity", "contract_scope")
        _, member, buyer = (graph.edges[k] for k in candidate.path)
        routes = _rows(graph, candidate.target, CONTRACT, member.source)
        contrary = tuple(r.id for r in routes)
        if routes:
            missing += ("shorter_contract_route",)
        policies = _rows(graph, candidate.target, POLICY, member.source)
        missing += ("parent_policy_scope_unverified" if policies else "review_policy_for",)
        memberships = _rows(graph, member.source, member.relation, member.target)
        mandates = _rows(graph, buyer.source, buyer.relation, buyer.target)
        supporting = tuple(r.id for r in policies + memberships + mandates
                           if r.id not in candidate.path)
        reads = {u for r in memberships for u in r.reads}
        pins = {graph.provenance[r.id].sha256 for r in memberships}
        if any(reads.intersection(r.reads) or graph.provenance[r.id].sha256 in pins
               for r in mandates):
            missing += ("shared_framework_source",)
    elif rule == OVERLAP:
        missing = ("framework_only", "eligible_competition",
                   "independent_price_support", "permitted_scope")
        lot = graph.edges[candidate.path[0]].target
        for endpoint, role, reason in ((candidate.source, "awarded", "performance_award"),
                                       (candidate.target, "unsuccessful", "unsuccessful_bidder")):
            rows = _rows(graph, endpoint, role, lot)
            if not rows:
                missing += (reason,)
            supporting += tuple(row.id for row in rows)
    else:
        missing = ("insufficient_raw_economics", "eligibility_and_scope_unverified")
    baseline = ("check_competition_context" if rule == COMPETITION else "compare_framework_scope",)
    return {
        "interval": interval, "before": baseline, "after": baseline, "removed": baseline,
        "missing": missing, "peer_ids": (), "counterevidence_ids": contrary,
        "supporting_ids": supporting,
        "alternative": ("Independent costing and ordinary specialist capacity."
                        if rule == COMPETITION else "Ordinary framework participation."),
        "discriminators": ("dated decision record and authority", "scope and independent terms"),
    }
