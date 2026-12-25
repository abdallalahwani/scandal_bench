"""Host-only discovery interfaces. Identifiers are opaque strings.

Dates are ISO calendar days, inclusive. An open end requires affirmative
support at the cutoff. Unknown dates are not open intervals. Reads identify
actual independently opened source units, never just a filing family.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Node:
    id: str
    kind: str
    canonical: str


@dataclass(frozen=True, slots=True)
class Edge:
    id: str
    source: str
    relation: str
    target: str
    start: str
    end: str | None
    published: str
    reads: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Provenance:
    sha256: str
    locator: str
    open_evidence: str | None = None


@dataclass(frozen=True, slots=True)
class Role:
    source_kind: str
    relation: str
    target_kind: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    cutoff: str
    provenance: dict[str, Provenance] = field(default_factory=dict)
    roles: tuple[Role, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    """Hypothesis only. Never insert this into the observation graph."""
    source: str
    relation: str
    target: str
    path: tuple[str, ...]
    evidence: tuple[str, ...]
    motif: str
