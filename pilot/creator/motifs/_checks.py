"""Local checks on typed, canonical observations in the host graph."""
from datetime import date

from ..schema import Edge


def _day(value: str) -> bool:
    if type(value) is not str:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def visible(edge: Edge, cutoff: str) -> bool:
    """Inclusive facts. The loader must certify any open interval."""
    return (
        _day(cutoff) and _day(edge.start) and _day(edge.published)
        and max(edge.start, edge.published) <= cutoff
        and (edge.end is None or (_day(edge.end) and cutoff <= edge.end))
        and type(edge.reads) is tuple and bool(edge.reads)
        and all(type(key) is str and bool(key.strip()) for key in edge.reads)
    )


def distinct(graph, *ids: str) -> bool:
    """Never treat aliases as distinct participants."""
    canonical = set()
    for key in ids:
        node = graph.nodes.get(key)
        if node is None or not node.canonical.strip() or node.canonical in canonical:
            return False
        canonical.add(node.canonical)
    return True


# Local work bounds, distinct from the host's global input/output limits.
MAX_NEIGHBORS = 64
MAX_INCIDENT = 256


def exclusion(graph, key: str) -> str | None:
    """Check the complete, indexed neighborhood before any expansion."""
    if graph.degree(key) > MAX_NEIGHBORS:
        return "hub"
    if len(graph.incident(key)) > MAX_INCIDENT:
        return "incident_limit"
    return None


def linked(graph, left: str, right: str) -> bool:
    """Conservative veto in both directions, including inactive observations."""
    return (min(left, right), max(left, right)) in graph.blocked_pairs
