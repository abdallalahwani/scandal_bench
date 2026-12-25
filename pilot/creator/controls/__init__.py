"""Host-only comparisons on one caller-supplied, masked opportunity pool."""
from collections import defaultdict
from datetime import date
from math import fsum, prod

from ._rank import SCALE, annotate, priority

MAX_POOL = 10_000
MAX_PROBES = 100_000

# (candidate signature, ordered steps). Each step names the traversed edge's
# direction, role and next node kind. No source paths, IDs or labels.
_MEMBER = "framework_supplier_of"
_SUB = ("supplier", "subcontract_to", "supplier")
RULES = (
    (("actor", "decision_role_at", "buyer"), (("out", "owns_shares_in", "parent"),
        ("out", "controls", "supplier"), ("in", "contracted_with", "buyer"))),
    (("parent", "decision_role_at", "buyer"), (("out", "controls", "supplier"),
        ("out", _MEMBER, "lot"), ("in", "framework_buyer_for", "buyer"))),
    (_SUB, (("out", _MEMBER, "lot"), ("in", _MEMBER, "supplier"))),
    (_SUB, (("out", "awarded", "lot"), ("in", "unsuccessful", "supplier"))),
    (("supplier", _MEMBER, "lot"), (("out", _MEMBER, "lot"),
                                    ("in", _MEMBER, "supplier"), ("out", _MEMBER, "lot"))),
)


class ControlLimit(ValueError):
    """No partial scores. Skipped includes the first uncompleted candidate."""
    def __init__(self, reason, examined, probes, skipped):
        super().__init__(reason)
        self.examined = examined
        self.probes = probes
        self.skipped = skipped


def _token(value):
    if type(value) is not str or not value or value.strip() != value:
        raise ValueError("invalid identifier")
    return value


def _day(value):
    if date.fromisoformat(_token(value)).isoformat() != value:
        raise ValueError("noncanonical date")
    return value


def _templates(rules):
    if type(rules) is not tuple or not 1 <= len(rules) <= 32:
        raise ValueError("expected bounded, preregistered rules")
    result = defaultdict(set)
    for rule in rules:
        if type(rule) is not tuple or len(rule) != 2:
            raise ValueError("invalid rule")
        signature, path = rule
        if (type(signature) is not tuple or len(signature) != 3
                or type(path) is not tuple or not 2 <= len(path) <= 3
                or any(type(step) is not tuple or len(step) != 3 for step in path)
                or path[-1][2] != signature[-1]):
            raise ValueError("invalid path signature")
        for token in signature:
            _token(token)
        for direction, role, kind in path:
            if direction not in ("in", "out"):
                raise ValueError("invalid traversal")
            _token(role)
            _token(kind)
        result[signature].add(path)
    return result


def _index(graph):
    """Recompute masked profiles from active Graph edges, never cached degrees."""
    cutoff = _day(graph.cutoff)
    if len(graph.nodes) > 100_000 or len(graph.edges) > 500_000:
        raise ValueError("graph limit")
    identities = set()
    kinds = {}
    for key, node in graph.nodes.items():
        if node.id != _token(key) or _token(node.canonical) in identities:
            raise ValueError("unresolved identity")
        identities.add(node.canonical)
        kinds[key] = _token(node.kind)
        if node.kind.casefold() in {"filing", "document", "disclosure", "record"}:
            raise ValueError("non-entity in graph")
    neighbors = defaultdict(set)
    adj = defaultdict(lambda: defaultdict(set))
    for edge in graph.edges.values():
        a, b, rel = edge.source, edge.target, _token(edge.relation)
        if (a not in kinds or b not in kinds or a == b or not edge.reads
                or rel.casefold() in {"filing", "alias", "same_as", "sameas", "disclosure"}
                or _day(edge.published) > cutoff or _day(edge.start) > cutoff
                or edge.end is not None and _day(edge.end) < cutoff):
            raise ValueError("expected active canonical observations")
        if edge.end is None:
            capture = getattr(graph, "provenance", {}).get(edge.id)
            _token(getattr(capture, "open_evidence", None))
        for x, y, direction in ((a, b, "out"), (b, a, "in")):
            neighbors[x].add(y)
            adj[x][direction, rel, kinds[y]].add(y)
            if len(neighbors[x]) > 10_000:
                raise ValueError("degree limit")
    buckets = {}
    strata = {}
    for x, kind in kinds.items():
        counts = tuple(sorted((k, len(v)) for k, v in adj[x].items()))
        profile = kind, len(neighbors[x]), counts
        strata[x] = buckets.setdefault(profile, len(buckets))
    return kinds, neighbors, adj, strata


def _key(item):
    return _token(item.source), _token(item.relation), _token(item.target)


def _walk(adj, a, b, templates, charge):
    """Walk existing typed prefixes only. The last step is a membership test."""
    paths = set()

    def visit(node, steps, middle):
        options = adj[node].get(steps[0], ())
        if len(steps) == 1:
            if b in options:
                paths.add(middle)
            return
        charge(len(options))
        for x in sorted(options):
            if x != a and x != b and x not in middle:
                visit(x, steps[1:], middle + (x,))

    for steps in sorted(templates):
        visit(a, steps, ())
    return paths


def compare_pool(graph, candidates, *, seed=0, rules=RULES):
    """Higher is first. Require a complete pre-veto pool, unique by directed triple."""
    priority(seed, ())
    templates = _templates(rules)
    keys = set()
    for i, item in enumerate(candidates):
        if i >= MAX_POOL:
            raise ControlLimit("opportunity limit", i + 1, 0, None)
        key = _key(item)
        if key in keys:
            raise ValueError("duplicate opportunity")
        keys.add(key)
    if any(v and ("truncat" in k or "limit" in k or k == "hub") for k, v in graph.stats.items()):
        raise ControlLimit("partial opportunity pool", len(keys), 0, None)
    kinds, neighbors, adj, profiles = _index(graph)
    rows, strata = {}, {}
    probes = 0

    def charge(count):
        nonlocal probes
        if probes + count > MAX_PROBES:
            raise ControlLimit("neighbor probe limit", len(keys), probes, len(keys) - len(rows))
        probes += count

    for a, relation, b in sorted(keys):
        key = a, relation, b
        if (a == b or a not in kinds or b not in kinds or b in neighbors[a]
                or (min(a, b), max(a, b)) in graph.blocked_pairs):
            raise ValueError("unknown endpoint, self or observed dyad")
        allowed = templates.get((kinds[a], relation, kinds[b]))
        if not allowed:
            raise ValueError("unknown candidate signature")
        start = probes
        charge(min(len(neighbors[a]), len(neighbors[b])))
        common = len(neighbors[a] & neighbors[b])
        paths = _walk(adj, a, b, allowed, charge)
        strata[key] = relation, profiles[a], profiles[b]
        weights = {p: 1 / prod(len(neighbors[v]) for v in p) for p in sorted(paths)}
        mass = fsum(weights.values())
        longer = [w for path, w in weights.items() if len(path) == 2]
        rows[key] = dict(simple=common, hub=len(neighbors[a]) + len(neighbors[b]),
                         typed_two=len(paths)-len(longer), typed_three=len(longer),
                         score_three=round(fsum(longer)*SCALE)/SCALE,
                         units=round(mass*SCALE),
                         random=priority(seed, (graph.nodes[a].canonical, relation,
                                                graph.nodes[b].canonical)),
                         probes=probes-start, opportunities=len(keys))
    annotate(rows, strata)
    return rows


def compare(graph, candidate, *, pool=None, seed=0, rules=RULES):
    """Singleton matching is unsupported. Use compare_pool once for a batch."""
    rows = compare_pool(graph, (candidate,) if pool is None else pool, seed=seed, rules=rules)
    key = _key(candidate)
    if key not in rows:
        raise ValueError("candidate outside pool")
    return rows[key]


def scores(graph, candidates, *, seed=0, rules=RULES):
    """Batch adapter for evaluation.blind. Never consume labels or target order."""
    rows = compare_pool(graph, candidates, seed=seed, rules=rules)
    return {k: dict(simple=r["simple"], hub=r["hub"], random=r["random"],
                    matched=r["matched"], graph=r["score"], probes=r["probes"]) for k, r in rows.items()}
