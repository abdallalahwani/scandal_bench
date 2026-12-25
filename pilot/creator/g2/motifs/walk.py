"""Event-partitioned traversal. No graph-wide pair table or in-memory index."""
from dataclasses import dataclass
from itertools import islice

from ..schema import Candidate


@dataclass(frozen=True, slots=True)
class Pattern:
    motif: str
    relation: str
    anchor: str
    outgoing: bool = False


PATTERNS = (
    Pattern("common_control", "bid_for", "lot"),
    Pattern("signed_control", "supplier_of", "lot"),
    Pattern("buyer_control", "contracted_with", "buyer", True),
)
BATCH = 128


def _add(stats, name, n=1):
    stats[name] = stats.get(name, 0) + n


def _members(db, anchor, pattern):
    col, other = ("source", "target") if pattern.outgoing else ("target", "source")
    return db.execute(f"""SELECT e.{other},min(e.id),count(*) FROM edges e
        JOIN nodes n ON n.id=e.{other} AND n.kind='company'
        WHERE e.{col}=? AND e.relation=? GROUP BY e.{other} ORDER BY e.{other}""",
                      (anchor, pattern.relation))


def _parents(db, child):
    return db.execute("""SELECT e.source,min(e.id),count(*) FROM edges e
        JOIN nodes n ON n.id=e.source AND n.kind='company'
        WHERE e.target=? AND e.relation='controls' GROUP BY e.source ORDER BY e.source""",
                      (child,))


def _prefixes(db, child):
    for parent, key, count in _parents(db, child):
        yield (parent,), (key,), count
        for top, second, n in _parents(db, parent):
            yield (top, parent), (second, key), n


def enumerate_candidates(db, *, part, parts, stats):
    """Reserve one fresh receipt per partition, including unstarted iterators."""
    if stats:
        raise ValueError("fresh partition stats required")
    stats["truncated"] = 0
    return _partition(db, part, parts, stats)


def _partition(db, part, parts, stats):
    if type(part) is not int or type(parts) is not int or not 0 <= part < parts:
        raise ValueError("invalid partition")
    roles = {tuple(row) for row in db.execute("SELECT source_kind,relation,target_kind FROM roles")}
    for key in ("truncated","skipped","joins","attempts","non_simple","emitted_paths"):
        stats.setdefault(key, 0)
    if ("company", "controls", "company") not in roles:
        _add(stats, "no_control_role")
        stats["complete"] = 1
        return
    for pattern in PATTERNS:
        role = ("company", pattern.relation, pattern.anchor)
        if (role[::-1] if pattern.outgoing else role) not in roles:
            continue
        for anchor, in db.execute(
                "SELECT id FROM nodes WHERE kind=? AND part % ?=? ORDER BY part,id",
                (pattern.anchor, parts, part)):
            _add(stats, "anchors")
            # Count distinct participants via covering indexes. Prefixes
            # are grouped per participant, never crossed across anchors.
            total = raw = 0
            for _, _, n in _members(db, anchor, pattern):
                total += 1
                raw += n
            _add(stats, "member_rows", raw)
            _add(stats, "parallel_rows", raw - total)
            if total < 2:
                _add(stats, "small_anchors")
                continue
            prefixes = _all_prefixes(db, anchor, pattern, stats)
            while batch := tuple(islice(prefixes, BATCH)):
                _add(stats, "prefix_batches")
                attempts = len(batch) * (total - 1)
                _add(stats, "attempts", attempts)
                _add(stats, pattern.motif + "_attempts", attempts)
                for right, other_key, _ in _members(db, anchor, pattern):
                    for left, key, chain, path in batch:
                        if left == right:
                            continue
                        _add(stats, "joins")
                        nodes = (*chain, left, anchor, right)
                        if len(set(nodes)) != len(nodes):
                            _add(stats, "non_simple")
                            continue
                        _add(stats, "emitted_paths")
                        yield Candidate(chain[0], "controls", right, path + (key, other_key),
                                        (), pattern.motif)
    stats["complete"] = 1


def _all_prefixes(db, anchor, pattern, stats):
    for left, key, _ in _members(db, anchor, pattern):
        for chain, path, n in _prefixes(db, left):
            _add(stats, "prefix_rows", n)
            yield left, key, chain, path
