"""Small independent oracles for blinded controls and retained witness slices.

Only use the supplied slice for positive evidence. Completeness and prior
equivalents must be checked separately against the full public inventory.
"""
from collections import defaultdict, deque
from datetime import date
from re import fullmatch


def require(ok, message):
    if not ok:
        raise ValueError(message)


def day(value):
    require(type(value) is str and date.fromisoformat(value).isoformat() == value, "date")
    return value


def identity(nodes):
    names = {}
    for node in nodes:
        require(node.id and node.canonical and node.id not in names, "node identity")
        names[node.id] = node.canonical
    return names


def check_fact(edge, pin):
    require(edge.id and edge.source and edge.target and edge.relation, "edge")
    require(type(pin.sha256) is str and fullmatch("[0-9a-f]{64}", pin.sha256)
            and type(pin.locator) is str and pin.locator.strip(), "provenance")
    require(type(edge.reads) is tuple and edge.reads and
            all(type(unit) is str and unit.strip() for unit in edge.reads)
            and len(set(edge.reads)) == len(edge.reads), "units")


def active(edge, pin, cutoff):
    check_fact(edge, pin)
    day(cutoff)
    start, published = day(edge.start), day(edge.published)
    if edge.end is None:
        require(type(pin.open_evidence) is str and pin.open_evidence.strip(), "unknown end")
        return max(start, published) <= cutoff
    end = day(edge.end)
    require(start <= end, "interval")
    return max(start, published) <= cutoff <= end


def masked_ids(nodes, facts, cutoff, withheld):
    """Reference closure for bounded control fixtures, before feature building.

    Include public inactive, self and alias bridges. Never return future rows.
    A raw pin here identifies one disclosure, not a bulk archive container.
    """
    names = identity(nodes)
    day(cutoff)
    index, keys, seen = defaultdict(list), {}, set()
    for edge, pin, _ in facts:
        require(edge.id not in seen, "duplicate")
        seen.add(edge.id)
        if day(edge.published) > cutoff:
            continue
        check_fact(edge, pin)
        pair = tuple(sorted((names[edge.source], names[edge.target])))
        tags = [('dyad', pair), ('pin', pin.sha256)] + [('unit', u) for u in edge.reads]
        keys[edge.id] = tags
        for tag in tags:
            index[tag].append(edge.id)
    removed = set(withheld)
    require(removed and removed <= keys.keys(), "unknown target")
    pending = deque(removed)
    while pending:
        for tag in keys[pending.popleft()]:
            for linked in index.pop(tag, ()):
                if linked not in removed:
                    removed.add(linked)
                    pending.append(linked)
    return frozenset(removed)


def witness(nodes, facts, cutoff, steps, independent, expected_units):
    """Check an independently specified directed path and all support citations.

    Each step is (edge id, actual source, relation, actual target, backwards).
    Extra citations such as counterevidence and peers contribute to cost.
    """
    names = identity(nodes)
    require(len(set(names.values())) == len(names), "ambiguous identity")
    units, sources, by_id = set(), {}, {}
    for edge, pin, _ in facts:
        require(edge.id not in by_id and active(edge, pin, cutoff), "duplicate or inactive")
        require(edge.source in names and edge.target in names and edge.source != edge.target,
                "endpoints")
        by_id[edge.id] = edge
        units.update(edge.reads)
        sources[edge.id] = pin.sha256
    require(0 < len(units) <= 12 and sorted(units) == sorted(expected_units), "read union")
    path = []
    for key, src, rel, dst, inverse in steps:
        require(type(inverse) is bool and key in by_id, "step")
        e = by_id[key]
        require((src, rel, dst) == (e.source, e.relation, e.target), "signature")
        a, b = (dst, src) if inverse else (src, dst)
        if not path:
            path.append(a)
        require(path[-1] == a and b not in path, "disconnected or cyclic")
        path.append(b)
    require(len(path) >= 3, "short path")
    consumed, pins = set(), set()
    for key in independent:
        require(key in by_id and sources[key] not in pins and
                consumed.isdisjoint(by_id[key].reads), "shared support")
        consumed.update(by_id[key].reads)
        pins.add(sources[key])
    return tuple(path), len(units)


def common_delta(db, source, left, right, *, remove="@virtual"):
    """Independent local single-parent closure for the supported majority case."""
    base = {}
    for company in (left,right):
        at = company
        visited = set()
        while True:
            require(at not in visited and len(visited) < 128, "cycle or node limit")
            visited.add(at)
            rows = db.execute("""SELECT id,source,relation FROM edges WHERE target=? AND
                relation IN ('controls','registered_psc','reported_share_interest') LIMIT 2""",
                (at,)).fetchall()
            if not rows:
                break
            require(len(rows) == 1 and rows[0][2] == "controls", "ambiguous control")
            k, parent, _ = rows[0]
            require(k != "@virtual" and at != right, "existing control")
            base[at] = (parent, k)
            at = parent

    def climb(node, rights):
        path = {}
        keys = ()
        while node in rights:
            node, token = rights[node]
            require(node not in path and len(path) < 127, "cycle or node limit")
            keys += (token,)
            path[node] = keys
        return path

    def overlap(rights):
        a,b = climb(left, rights),climb(right, rights)
        return set(a) & set(b)

    before = overlap(base)
    require(not before and source in climb(left,base), "no new control")
    proposal = dict(base)
    proposal[right] = (source, "@virtual")
    require(source in overlap(proposal), "no shared controller")
    path = climb(left, proposal)[source]+("@virtual",)
    restored = {k:v for k,v in proposal.items() if v[1] != remove}
    require(restored == base and overlap(restored) == before, "wrong inverse")
    return {path}
