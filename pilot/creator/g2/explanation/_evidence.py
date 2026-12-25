"""Bounded lookups for one shortlisted witness. No traversal of the store."""
from datetime import date
import re

MAX_FACTS = 512


def token(value):
    if type(value) is not str or not 0 < len(value) <= 16384 or not value.strip():
        raise ValueError("expected bounded evidence text")
    return value


def day(value):
    if date.fromisoformat(token(value)).isoformat() != value:
        raise ValueError("expected ISO calendar day")
    return value


def _fact(key, row, cutoff):
    edge, pin, family = row
    if edge.id != key or not re.fullmatch("[0-9a-f]{64}", token(pin.sha256)):
        raise ValueError("mismatched evidence identifier or source hash")
    start, published = day(edge.start), day(edge.published)
    if edge.end is None:
        token(pin.open_evidence)
    elif day(edge.end) < start or pin.open_evidence is not None:
        raise ValueError("invalid source interval")
    if type(edge.reads) is not tuple or not 1 <= len(edge.reads) <= 256:
        raise ValueError("missing or oversized document references")
    reads = list(map(token, edge.reads))
    if len(set(reads)) != len(reads) or edge.source == edge.target:
        raise ValueError("duplicate read or self-link")
    return dict(id=key, source=token(edge.source), relation=token(edge.relation),
                target=token(edge.target), start=start, end=edge.end, published=published,
                active=start <= cutoff and published <= cutoff and
                (edge.end is None or cutoff <= edge.end),
                reads=reads, sha256=pin.sha256, family=token(family),
                locator=token(pin.locator), open_evidence=pin.open_evidence)


def collect(candidate, groups, cutoff, lookup):
    """Keep citation roles separate even when several roles cite one fact."""
    cutoff = day(cutoff)
    if (type(candidate.path) is not tuple or not 2 <= len(candidate.path) <= 8
            or type(candidate.evidence) is not tuple or len(candidate.evidence) > 64):
        raise ValueError("invalid path or evidence length")
    ids = tuple(map(token, candidate.path + candidate.evidence))
    if len(set(ids)) != len(ids):
        raise ValueError("repeated primary evidence")
    roles = {}
    for role, keys in (("path", candidate.path), ("evidence", candidate.evidence), *groups.items()):
        if type(keys) not in (tuple, list) or len(keys) > MAX_FACTS:
            raise ValueError("invalid witness references")
        for key in keys:
            if key == "@virtual":
                raise ValueError("virtual link cannot be an observation")
            labels = roles.setdefault(token(key), [])
            if role in labels or len(roles) > MAX_FACTS:
                raise ValueError("duplicate or oversized witness")
            labels.append(role)
    facts = []
    units = {}
    at = token(candidate.source)
    visited = {at}
    for key, labels in roles.items():
        fact = _fact(key, lookup(key), cutoff)
        fact["roles"] = labels
        if "path" in labels:
            a, b = fact["source"], fact["target"]
            if at not in (a, b):
                raise ValueError("disconnected path")
            nxt = b if a == at else a
            if nxt in visited:
                raise ValueError("cycle in observed path")
            fact["traversal"] = [at, nxt]
            visited.add(nxt)
            at = nxt
        for unit in fact["reads"]:
            units.setdefault(unit, []).append(key)
        facts.append(fact)
    if at != token(candidate.target):
        raise ValueError("wrong path endpoint")
    budget = dict(units=list(units), distinct=len(units), limit=12,
                  within_limit=len(units) <= 12, basis="distinct cited units only")
    cues = dict(shared_units=[u for u, keys in units.items() if len(keys) > 1],
                distinct_pins=len({f["sha256"] for f in facts}),
                distinct_families=len({f["family"] for f in facts}),
                outside_window=[f["id"] for f in facts if not f["active"]])
    return facts, budget, cues
