"""Deterministic, bounded observation graph for one inclusive cutoff."""

from collections import Counter
from datetime import date
import re

from .schema import Edge, Node, Provenance, Role, Snapshot


MAX_NODES = 100_000
MAX_EDGES = 500_000
MAX_DEGREE = 10_000

DEFAULT_ROLES = (
    Role("actor", "owns_shares_in", "parent"),
    Role("parent", "controls", "supplier"),
    Role("buyer", "contracted_with", "supplier"),
    Role("buyer", "review_policy_for", "supplier"),
    Role("actor", "decision_role_at", "buyer"),
    Role("actor", "delegated_decision_at", "buyer"),
    Role("buyer", "independent_clearance_for", "actor"),
    Role("supplier", "framework_supplier_of", "lot"),
    Role("buyer", "framework_buyer_for", "lot"),
    Role("parent", "decision_role_at", "buyer"),
    Role("supplier", "awarded", "lot"),
    Role("supplier", "unsuccessful", "lot"),
    Role("supplier", "subcontract_to", "supplier"),
)

_SOURCE_KINDS = frozenset({
    "filing", "document", "notice", "source", "record", "read", "file", "page",
    "disclosure", "alias", "aliases", "doc", "pdf", "attachment", "report",
})


def _token(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value.strip() == value


def _alias(label: str) -> bool:
    return re.sub(r"[^a-z0-9]", "", label.casefold()) in {
        "alias", "aliases", "aliasof", "isaliasof", "sameas", "owlsameas", "aka",
        "alsoknownas", "sameentity", "sameentityas", "equivalentto",
    }


def _roles(declared: tuple[Role, ...]) -> tuple[Role, ...]:
    """A nonempty declaration replaces the defaults, never widening implicitly."""
    if not isinstance(declared, tuple) or len(declared) > MAX_EDGES:
        raise ValueError("Invalid role declaration")
    roles = declared or DEFAULT_ROLES
    for role in roles:
        if not isinstance(role, Role) or not all(map(_token, (
                role.source_kind, role.relation, role.target_kind))):
            raise ValueError("Invalid role")
        for kind in (role.source_kind, role.target_kind):
            words = re.sub(r"([a-z])([A-Z])", r"\1_\2", kind).casefold()
            tokens = re.split(r"[^a-z0-9]+", words)
            if _alias(kind) or any(t.removesuffix("s") in _SOURCE_KINDS
                                   or t in _SOURCE_KINDS for t in tokens):
                raise ValueError("Source units cannot be graph nodes")
    if len(set(roles)) != len(roles):
        raise ValueError("Duplicate role")
    return tuple(sorted(roles, key=lambda r: (r.source_kind, r.relation, r.target_kind)))


def _day(value: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Expected ISO calendar day")
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError("Expected ISO calendar day")
    return day


def _check_provenance(edge: Edge, pin: Provenance) -> None:
    if (not isinstance(pin, Provenance) or not isinstance(pin.sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", pin.sha256)
            or not _token(pin.locator)
            or (edge.end is None and not _token(pin.open_evidence))
            or (edge.end is not None and pin.open_evidence is not None)):
        raise ValueError("Invalid provenance or missing open-interval evidence")


def _inactive(edge: Edge, cutoff: date) -> str | None:
    try:
        start = _day(edge.start)
        end = None if edge.end is None else _day(edge.end)
    except ValueError:
        return "invalid_date"
    if end is not None and end < start:
        return "invalid_interval"
    if start > cutoff:
        return "future"
    if end is not None and end < cutoff:
        return "expired"
    return None


class Graph:
    """Reject ambiguous identities and fail whole inputs over the resource caps."""

    def __init__(self, snapshot: Snapshot, *, max_nodes: int = MAX_NODES,
                 max_edges: int = MAX_EDGES, max_degree: int = MAX_DEGREE):
        for limit, maximum in ((max_nodes, MAX_NODES), (max_edges, MAX_EDGES),
                               (max_degree, MAX_DEGREE)):
            if type(limit) is not int or not 0 <= limit <= maximum:
                raise ValueError("Invalid graph limit")
        if len(snapshot.nodes) > max_nodes or len(snapshot.edges) > max_edges:
            raise ValueError("Snapshot exceeds graph limits")
        cutoff = _day(snapshot.cutoff)
        self.cutoff = snapshot.cutoff
        self.stats: Counter[str] = Counter()
        self.provenance: dict[str, Provenance] = {}
        self.rejected: Counter[str] = Counter()
        self.nodes: dict[str, Node] = {}
        self.edges: dict[str, Edge] = {}
        for rows, cls in ((snapshot.nodes, Node), (snapshot.edges, Edge)):
            if not all(isinstance(row, cls) and _token(row.id) for row in rows):
                raise ValueError("Invalid graph row or identifier")
            if len({row.id for row in rows}) != len(rows):
                raise ValueError("Duplicate identifier")

        if not isinstance(snapshot.provenance, dict):
            raise ValueError("Malformed provenance")
        edge_ids = {edge.id for edge in snapshot.edges}
        missing = len(edge_ids - snapshot.provenance.keys())
        orphan = len(snapshot.provenance.keys() - edge_ids)
        if missing or orphan:
            raise ValueError(f"Provenance mismatch: missing={missing}, orphan={orphan}")

        self.roles = _roles(snapshot.roles)
        allowed = set(self.roles)
        kinds = {kind for role in self.roles for kind in (role.source_kind, role.target_kind)}

        # Resolve availability and explicit identity conflicts before admitting
        # any endpoint. Even a later-sorted alias invalidates both neighborhoods.
        available = []
        aliases = set()
        for edge in sorted(snapshot.edges, key=lambda e: e.id):
            a, b = edge.source, edge.target
            if not all(map(_token, (a, b, edge.relation))):
                raise ValueError("Invalid edge endpoints or relation")
            _check_provenance(edge, snapshot.provenance[edge.id])
            try:
                published = _day(edge.published)
            except ValueError:
                self.rejected["invalid_date"] += 1
                continue
            if published > cutoff:
                self.rejected["future"] += 1
                continue
            available.append(edge)
            if _alias(edge.relation):
                aliases.update((a, b))

        canonical = Counter(n.canonical for n in snapshot.nodes if _token(n.canonical))
        for node in sorted(snapshot.nodes, key=lambda n: n.id):
            if not _token(node.kind) or node.kind not in kinds:
                self.rejected["non_entity"] += 1
            elif node.id in aliases or not _token(node.canonical) or canonical[node.canonical] != 1:
                self.rejected["alias"] += 1
            else:
                self.nodes[node.id] = node

        incident: dict[str, list[Edge]] = {key: [] for key in self.nodes}
        neighbors: dict[str, set[str]] = {key: set() for key in self.nodes}
        facts = set()
        pairs = set()
        for edge in available:
            a, b = edge.source, edge.target
            facts.add((a, edge.relation, b))
            pairs.add((min(a, b), max(a, b)))
            if a == b or _alias(edge.relation):
                reason = "alias"
            elif a not in self.nodes or b not in self.nodes:
                reason = "missing_endpoint"
            elif Role(self.nodes[a].kind, edge.relation, self.nodes[b].kind) not in allowed:
                reason = "invalid_role"
            elif (not isinstance(edge.reads, tuple) or not edge.reads
                  or not all(map(_token, edge.reads)) or len(set(edge.reads)) != len(edge.reads)):
                reason = "invalid_reads"
            else:
                reason = _inactive(edge, cutoff)
            if reason:
                self.rejected[reason] += 1
                continue
            self.edges[edge.id] = edge
            self.provenance[edge.id] = snapshot.provenance[edge.id]
            for key, other in ((a, b), (b, a)):
                neighbors[key].add(other)
                if len(neighbors[key]) > max_degree:
                    raise ValueError("Degree exceeds graph limit")
                incident[key].append(edge)

        self.blocked_links = frozenset(facts)
        self.blocked_pairs = frozenset(pairs)
        self._incident = {k: tuple(v) for k, v in incident.items()}
        self._neighbors = {k: tuple(sorted(v)) for k, v in neighbors.items()}

    def observed(self, a: str, b: str) -> bool:
        return (min(a, b), max(a, b)) in self.blocked_pairs

    def blocked(self, source: str, relation: str, target: str) -> bool:
        return (source, relation, target) in self.blocked_links

    def incident(self, node_id: str) -> tuple[Edge, ...]:
        return self._incident[node_id]

    def neighbors(self, node_id: str) -> tuple[str, ...]:
        return self._neighbors[node_id]

    def degree(self, node_id: str) -> int:
        return len(self._neighbors[node_id])
