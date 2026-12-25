"""Local lookups only. Never enumerate a neighborhood to explain a proposal."""
from bisect import bisect_left
from datetime import date
import re


def token(text):
    if type(text) is not str or not 0 < len(text) <= 4096 or text.strip() != text:
        raise ValueError("invalid or oversized evidence field")
    return text


def day(value):
    if date.fromisoformat(token(value)).isoformat() != value:
        raise ValueError("expected ISO calendar day")
    return value


def _lookup(table, key):
    try:
        return table[key]
    except KeyError:
        raise ValueError("unknown record or missing provenance") from None


def _node(graph, key):
    node = _lookup(graph.nodes, token(key))
    kind = token(node.kind)
    artifacts = {"filing", "document", "disclosure", "record", "notice", "source", "read", "file", "page"}
    if node.id != key or artifacts.intersection(re.split("[^a-z0-9]+", kind.casefold())):
        raise ValueError("invalid entity")
    degree = graph.degree(key)
    if type(degree) is not int or degree < 1:
        raise ValueError("invalid neighbor count")
    return dict(id=key, kind=kind, canonical=token(node.canonical), degree=degree)


def _fact(graph, key, cutoff):
    edge = _lookup(graph.edges, token(key))
    pin = _lookup(graph.provenance, key)
    if edge.id != key or not re.fullmatch("[a-f0-9]{64}", token(pin.sha256)):
        raise ValueError("invalid provenance")
    if (max(day(edge.start), day(edge.published)) > cutoff or
            edge.end is not None and day(edge.end) < cutoff):
        raise ValueError("edge outside effective or publication window")
    if edge.end is None:
        token(pin.open_evidence)
    elif pin.open_evidence is not None:
        raise ValueError("unexpected open-end attribution")
    if type(edge.reads) is not tuple or not 1 <= len(edge.reads) <= 256:
        raise ValueError("invalid read units")
    reads = [token(unit) for unit in edge.reads]
    if len(set(reads)) != len(reads):
        raise ValueError("duplicate unit within observation")
    return dict(id=key, source=token(edge.source), relation=token(edge.relation),
                target=token(edge.target), start=edge.start, end=edge.end,
                published=edge.published, reads=reads, sha256=pin.sha256,
                locator=token(pin.locator), open_evidence=pin.open_evidence)


def _role_key(role):
    return role.source_kind, role.relation, role.target_kind


def observations(graph, candidate, references=()):
    cutoff = day(graph.cutoff)
    path, extra = candidate.path, candidate.evidence
    if (type(path) is not tuple or not 2 <= len(path) <= 4 or
            type(extra) is not tuple or len(extra) > 64):
        raise ValueError("expected 2–4 steps and at most 64 additional edges")
    keys = tuple(map(token, path + extra))
    if len(keys) != len(set(keys)):
        raise ValueError("repeated observation")
    keys = tuple(dict.fromkeys(keys + references))
    if len(keys) > 68:
        raise ValueError("too many observations")
    current = token(candidate.source)
    target = token(candidate.target)
    if current == target or graph.observed(current, target):
        raise ValueError("self-link or already recorded pair")
    nodes, units, steps, evidence = {}, {}, [], []
    visited = {current}
    for i, key in enumerate(keys):
        fact = _fact(graph, key, cutoff)
        source, dest = fact["source"], fact["target"]
        if source == dest:
            raise ValueError("self-linked observation")
        for endpoint in (source, dest):
            if endpoint not in nodes:
                nodes[endpoint] = _node(graph, endpoint)
        # Graph canonicalizes declarations in lexical order.
        if hasattr(graph, "roles"):
            signature = (nodes[source]["kind"], fact["relation"], nodes[dest]["kind"])
            pos = bisect_left(graph.roles, signature, key=_role_key)
            if pos == len(graph.roles) or _role_key(graph.roles[pos]) != signature:
                raise ValueError("undeclared observed role")
        for unit in fact["reads"]:
            units[unit] = None
        if i >= len(path):
            evidence.append(fact)
            continue
        if current not in (source, dest):
            raise ValueError("disconnected path")
        following = dest if current == source else source
        if following in visited:
            raise ValueError("non-simple path")
        # Traversal against an arrow must never change who held which role.
        fact["traversal"] = {"from": current, "to": following}
        steps.append(fact)
        visited.add(following)
        current = following
    if current != target or len({n["canonical"] for n in nodes.values()}) != len(nodes):
        raise ValueError("wrong destination or ambiguous identity")
    return list(nodes.values()), steps, evidence, list(units)
