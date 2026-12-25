"""Frozen masked opportunities independent of labels, scores and search vetoes."""
from collections import defaultdict

MEMBER = "framework_supplier_of"
# Four kinds, with the sign specifying traversal relative to observed orientation.
WALKS = {
    MEMBER: ((("supplier", "lot", "supplier", "lot"),
              ("+" + MEMBER, "-" + MEMBER, "+" + MEMBER)),),
    "decision_role_at": (
        (("actor", "parent", "supplier", "buyer"),
         ("+owns_shares_in", "+controls", "-contracted_with")),
        (("parent", "supplier", "lot", "buyer"),
         ("+controls", "+" + MEMBER, "-framework_buyer_for")),
    ),
}


def _anchors(graph, kinds, steps):
    # One deterministic witness per directed adjacency, not per filing.
    left, middle, right = defaultdict(dict), {}, defaultdict(dict)
    for e in graph.edges.values():
        for i, step in enumerate(steps):
            if e.relation != step[1:]:
                continue
            a, b = (e.source, e.target) if step[0] == "+" else (e.target, e.source)
            if (graph.nodes[a].kind, graph.nodes[b].kind) != kinds[i:i+2]:
                continue
            if i == 0:
                left[b].setdefault(a, e.id)
            elif i == 1:
                middle.setdefault((a, b), e.id)
            else:
                right[a].setdefault(b, e.id)
    for x, y in sorted(middle):
        first, last = left[x], right[y]
        size = (len(first) - (y in first)) * (len(last) - (x in last))
        if size:
            yield x, y, first, middle[x, y], last, size


def opportunities(graph, *, relation=MEMBER):
    """Count non-backtracking walks before expanding bounded typed adjacency."""
    from ..schema import Candidate

    stats = graph.stats
    if relation not in WALKS:
        raise ValueError("no predeclared recovery walk")
    for kinds, steps in WALKS[relation]:
        for x, y, _, _, _, size in _anchors(graph, kinds, steps):
            stats["blind_possible_walks"] += size
            if max(graph.degree(x), graph.degree(y)) > 64:
                stats["blind_degree_skipped_walks"] += size
                stats["blind_truncated"] += 1
    for kinds, steps in WALKS[relation]:
        for x, y, first, mid, last, _ in _anchors(graph, kinds, steps):
            if max(graph.degree(x), graph.degree(y)) > 64:
                continue
            for a in first:
                if a == y:
                    continue
                for b in last:
                    if b == x:
                        continue
                    if stats["blind_walks"] >= 100_000:
                        stats["blind_budget_skipped_walks"] = (
                            stats["blind_possible_walks"] - stats["blind_degree_skipped_walks"]
                            - stats["blind_walks"])
                        stats["blind_truncated"] += 1
                        return
                    stats["blind_walks"] += 1
                    if a == b or graph.observed(a, b):
                        stats["blind_blocked"] += 1
                        continue
                    yield Candidate(a, relation, b, (first[a], mid, last[b]), (), "role_walk")
