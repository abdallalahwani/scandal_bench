"""G1: conservative checks on an inquiry, never a conclusion about conduct."""

BASE = ("check_contract_review",)
ADDED = BASE + ("review_indirect_interest",)
AUTHORITY = "decision_role_at"


def _reach(graph, c, supplier, contract, assessment, reasons):
    # Join existing actor mandates against supplier contracts, including other
    # buyers. A qualifying increment has exactly one new path and no old path.
    buyers = {e.target for e in graph.incident(c.source)
              if e.source == c.source and e.relation in (AUTHORITY, "delegated_decision_at")}
    contracts = tuple(e for e in graph.incident(supplier)
                      if e.target == supplier and e.relation == "contracted_with")

    def witnesses(authorities):
        return {e.id for e in contracts if e.source in authorities}

    with_role = buyers | {c.target}
    before = witnesses(buyers)
    after = witnesses(with_role)
    removed = witnesses(with_role - {c.target})
    if before or after != {contract.id} or removed != before:
        reasons.add("not_unique_increment")
    expected = {
        "before": {"count": 0, "paths": ()},
        "after": {"count": 1, "paths": (("@virtual", contract.id),)},
        "removed": {"count": 0, "paths": ()},
    }
    if assessment.get("reachability") != expected:
        reasons.add("unverified_reachability")
    if (assessment["before"], assessment["after"], assessment["removed"]) != (BASE, ADDED, BASE):
        reasons.add("no_reversible_inquiry")


def _verify_interest(graph, c, a, reasons):
    if c.relation != AUTHORITY or len(c.path) != 3 or len(c.evidence) != 1:
        reasons.add("incomplete_interest_chain")
        return
    own, control, contract, policy = (graph.edges[i] for i in c.path + c.evidence)
    parent, supplier = own.target, control.target
    chain = (c.source, parent, supplier, c.target)
    if (tuple(graph.nodes[n].kind for n in chain) != ("actor", "parent", "supplier", "buyer")
            or len({graph.nodes[n].canonical for n in chain}) != 4
            or own.source != c.source or control.source != parent
            or (contract.source, contract.target) != (c.target, supplier)
            or (policy.source, policy.target) != (c.target, supplier)
            or (own.relation, control.relation, contract.relation, policy.relation)
            != ("owns_shares_in", "controls", "contracted_with", "review_policy_for")):
        reasons.add("wrong_directed_chain")
        return
    for fact in (own, control, contract, policy):
        if sum((e.source, e.relation, e.target) == (fact.source, fact.relation, fact.target)
               for e in graph.incident(fact.source)) != 1:
            reasons.add("ambiguous_active_fact")
    if any(row.start >= graph.cutoff for row in (own, control, policy)):
        reasons.add("no_prior_interest_or_policy")
    if graph.observed(c.source, c.target) or "@virtual" in graph.edges:
        reasons.add("existing_or_reserved")
    peers = a["peer_ids"]
    if len(peers) != 2:
        reasons.add("insufficient_role_peers")
    actors, buyers = {c.source}, {c.target}
    for key in peers:
        peer = graph.edges[key]
        if (peer.relation != AUTHORITY or graph.nodes[peer.source].kind != "actor"
                or graph.nodes[peer.target].kind != "buyer" or peer.source in actors
                or peer.target in buyers):
            reasons.add("invalid_role_peer")
        actors.add(peer.source)
        buyers.add(peer.target)
    reads, pins = set(), set()
    for key in c.path + c.evidence + peers:
        row, digest = graph.edges[key], graph.provenance[key].sha256
        if (row.published > graph.cutoff or row.start > graph.cutoff or
                (row.end is not None and row.end < graph.cutoff)):
            reasons.add("inactive_evidence")
        if digest in pins or reads.intersection(row.reads):
            reasons.add("dependent_evidence")
        reads.update(row.reads)
        pins.add(digest)
    if len(reads) > 12:
        reasons.add("read_budget")
    _reach(graph, c, supplier, contract, a, reasons)


def evaluate(graph, candidate):
    """Binary predicate satisfaction. Malformed graph/candidate contracts raise."""
    from ..motifs import assess

    a = assess(graph, candidate)
    reasons = set(a["missing"])
    if a["counterevidence_ids"]:
        reasons.add("counterevidence")
    if not a["alternative"].strip() or not any(t.strip() for t in a["discriminators"]):
        reasons.add("no_distinguishing_test")
    diagnostics = {}
    if candidate.motif == "indirect_interest":
        _verify_interest(graph, candidate, a, reasons)
    else:
        reasons.add("structural_only")
        if candidate.motif == "framework_control":
            control, member, buyer = (graph.edges[i] for i in candidate.path)
            shorter = tuple(e for e in graph.incident(candidate.target)
                            if (e.source, e.relation, e.target)
                            == (candidate.target, "contracted_with", control.target))
            diagnostics["shorter_contract_ids"] = tuple(e.id for e in shorter)
            diagnostics["shared_notice"] = bool(set(member.reads).intersection(buyer.reads))
            if shorter:
                reasons.add("shorter_contract_path")
            if diagnostics["shared_notice"]:
                reasons.add("dependent_framework_roles")
    passed = float(not reasons)
    return dict(change=passed, quality=passed, reasons=sorted(reasons),
                assessment=a, diagnostics=diagnostics)
