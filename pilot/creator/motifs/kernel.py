"""Directed two/three-hop joins over a bounded, validated observation Graph."""
from dataclasses import dataclass

from ..schema import Role
from ._checks import exclusion, linked

MAX_JOINS = 100_000
MAX_PROPOSALS = 10_000


@dataclass(frozen=True)
class Step:
    relation: str
    forward: bool = True


@dataclass(frozen=True)
class Pattern:
    name: str
    kinds: tuple[str, ...]
    steps: tuple[Step, ...]
    proposed: str

    def __post_init__(self):
        if (len(self.steps) not in (2, 3) or len(self.kinds) != len(self.steps) + 1
                or any(type(s.forward) is not bool for s in self.steps)
                or any(type(v) is not str or not v.strip()
                       for v in (*self.kinds, self.name, self.proposed,
                                 *(s.relation for s in self.steps)))):
            raise ValueError("Invalid pattern")
        # Makes exact simple-path cardinality constant time per middle edge.
        if len(self.steps) == 3 and len(set(self.kinds)) != 4:
            raise ValueError("Three-hop patterns require distinct node kinds")


def _buckets(graph, rule, i):
    step = rule.steps[i]
    left, right = rule.kinds[i:i+2]
    result = {}
    for e in graph.edges.values():
        if e.relation != step.relation:
            continue
        a, b = (e.source, e.target) if step.forward else (e.target, e.source)
        if graph.nodes[a].kind == left and graph.nodes[b].kind == right:
            anchor, other = (b, a) if i == 0 else (a, b)
            result.setdefault(anchor, {}).setdefault(other, e)
    return result


def _centers(graph, rule):
    first = _buckets(graph, rule, 0)
    last = _buckets(graph, rule, len(rule.steps) - 1)
    if len(rule.steps) == 2:
        for anchor, left in first.items():
            right = last.get(anchor, {})
            count = len(left) * len(right) - len(left.keys() & right.keys())
            if count:
                yield (anchor,), left, (), right, count
    else:
        for a, rows in _buckets(graph, rule, 1).items():
            if a in first:
                for b, edge in rows.items():
                    if b in last:
                        yield (a, b), first[a], (edge.id,), last[b], len(first[a]) * len(last[b])


def _skip(stats, reason, count):
    stats["motif_truncated"] += 1
    stats["motif_skipped_" + reason] += count


def matches(graph, patterns: tuple[Pattern, ...], *, require_role=False):
    """Count typed paths before caps, then expand local continuations only.

    Graph iteration is ID ordered. Parallel assertions use the first witness.
    Different centers remain separate paths even for the same proposed triple.
    Exhaust before scoring. Missing a path to any cap vetoes promotion.
    """
    if (type(patterns) is not tuple or not 1 <= len(patterns) <= 8
            or len({p.name for p in patterns}) != len(patterns)):
        raise ValueError("Require one to eight distinct patterns")
    stats = graph.stats
    joins = emitted = 0
    for rule in patterns:
        allowed = not require_role or Role(rule.kinds[0], rule.proposed, rule.kinds[-1]) in graph.roles
        for center, left, middle, right, count in _centers(graph, rule):
            stats["motif_paths"] += count
            stats["motif_paths_" + rule.name] += count
            if not allowed:
                stats["motif_skipped_undeclared_role"] += count
                continue
            reason = next((r for n in center if (r := exclusion(graph, n))), None)
            if reason:
                _skip(stats, reason, count)
                continue
            remaining = count
            for a, first in left.items():
                if not remaining or joins >= MAX_JOINS or emitted >= MAX_PROPOSALS:
                    break
                for b, last in right.items():
                    if joins >= MAX_JOINS or emitted >= MAX_PROPOSALS:
                        break
                    if a == b:
                        continue
                    remaining -= 1
                    joins += 1
                    stats["motif_joins"] += 1
                    reason = exclusion(graph, a) or exclusion(graph, b)
                    if reason:
                        _skip(stats, "endpoint_" + reason, 1)
                    elif linked(graph, a, b):
                        stats["motif_blocked"] += 1
                    else:
                        emitted += 1
                        stats["motif_proposals"] += 1
                        yield rule, a, b, (first.id, *middle, last.id)
            if remaining:
                _skip(stats, "join_limit" if joins >= MAX_JOINS else "proposal_limit", remaining)
