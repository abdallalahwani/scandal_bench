"""Bounded upward traversal of vetted corporate rights, without mutating input."""
from collections import deque
from dataclasses import dataclass

VIRTUAL = "@virtual"


class Incomplete(ValueError):
    """The topology does not support an unambiguous complete comparison."""


@dataclass(frozen=True, slots=True)
class Bounds:
    nodes: int = 128
    depth: int | None = None
    rows: int = 256

    def __post_init__(self):
        limits = (self.nodes, self.rows) if self.depth is None else (self.nodes, self.rows, self.depth)
        if any(type(n) is not int or n < 1 for n in limits):
            raise ValueError("positive integer bounds required")


def ancestors(root, incoming, overlay=None, *, bounds=Bounds()):
    """Return one shortest reverse witness per reachable vertex, including root.

    incoming(v) yields ordered (controller, fact_id) pairs, filtered to
    compatible rights effective throughout the relevant period. Enforce
    the raw row limit even for parallel assertions. Check all edges in
    the bounded closure for cycles, including non-tree edges.
    """
    paths = {root: ()}
    pending = deque([root])
    degree = {root: 0}
    links = {}
    rows = 0
    while pending:
        node = pending.popleft()
        parents = links[node] = set()
        for parent, key in incoming(node):
            rows += 1
            if rows > bounds.rows:
                raise Incomplete("control_rows")
            if not parent or not key or key == VIRTUAL:
                raise Incomplete("invalid_control")
            parents.add(parent)
            if parent not in paths:
                paths[parent] = paths[node] + (key,)
                pending.append(parent)
        if overlay and node == overlay[1]:
            parent = overlay[0]
            if parent in parents:
                raise Incomplete("existing_control")
            parents.add(parent)
            if parent not in paths:
                paths[parent] = paths[node] + (VIRTUAL,)
                pending.append(parent)
        if len(paths) > bounds.nodes:
            raise Incomplete("control_nodes")
        for parent in parents:
            degree[parent] = degree.get(parent, 0) + 1
    ready = deque(k for k in degree if not degree[k])
    depth = {root: 0}
    while ready:
        node = ready.popleft()
        for parent in links[node]:
            depth[parent] = max(depth.get(parent, 0), depth[node] + 1)
            degree[parent] -= 1
            if not degree[parent]:
                ready.append(parent)
    if any(degree.values()):
        raise Incomplete("control_cycle")
    # An acyclic closure has at most nodes - 1 hops. Only an explicitly
    # requested tighter bound can truncate a fully visited DAG by depth.
    if bounds.depth is not None and max(depth.values()) > bounds.depth:
        raise Incomplete("control_depth")
    return paths


def contrast(left, right, source, target, incoming, *, bounds=Bounds()):
    """Separate observed, augmented and restored views, each fully retraversed."""
    def trace(overlay):
        a, b = (ancestors(n, incoming, overlay, bounds=bounds) for n in (left, right))
        common = sorted(a.keys() & b.keys())
        return {"count": len(common), "controllers": tuple(common),
                "paths": tuple((a[k], b[k]) for k in common)}, a, b

    before = trace(None)
    after = trace((source, target))
    removed = trace(None)
    if removed != before:
        raise Incomplete("unstable_restoration")
    original, a, b = before
    if left == right or source not in a or target not in b or source in (left, right):
        raise Incomplete("wrong_orientation")
    if original["count"]:
        raise Incomplete("prior_common_control")
    if source not in after[2] or VIRTUAL not in after[2][source]:
        raise Incomplete("no_increment")
    return dict(before=original, after=after[0], removed=removed[0])
