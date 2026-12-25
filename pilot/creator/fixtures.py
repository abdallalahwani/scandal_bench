"""Opaque software fixtures only. No retained case data or external I/O."""
from hashlib import sha256

from .schema import Edge, Node, Provenance, Snapshot


def indirect(*, placement=(0, 1, 2, 3), equal=False):
    nodes, edges, pins = {}, [], {}
    cutoff = "2001-04-01"

    def fact(key, source, relation, target, start="2001-01-01"):
        edges.append(Edge(key, source, relation, target, start, "2001-12-31",
                          start, (key,)))
        pins[key] = Provenance(sha256(key.encode()).hexdigest(), "/facts/" + key)

    # Balanced 2x2 intermediate degrees. Neither degree alone identifies
    # the highest-weight path. Endpoint degrees and role profiles match.
    for group, i in enumerate(placement):
        a, p, s, b = [f"{k}{i}" for k in "apsb"]
        nodes.update({a:"actor", p:"parent", s:"supplier", b:"buyer"})
        fact(a, a, "owns_shares_in", p)
        fact(p, p, "controls", s)
        fact(b, b, "contracted_with", s, "2001-02-01")
        fact("scope"+b, b, "review_policy_for", s)
        if not equal and group & 2:
            nodes["extra"+p] = "parent"
            fact("extra"+p, "extra"+p, "controls", s)
        if not equal and group & 1:
            nodes["extra"+s] = "supplier"
            fact("extra"+s, p, "controls", "extra"+s)
    for i in range(2):
        a, b = "x"+str(i), "y"+str(i)
        nodes.update({a:"actor", b:"buyer"})
        fact(a, a, "decision_role_at", b)
    return Snapshot(tuple(Node(k, v, k) for k,v in nodes.items()), tuple(edges), cutoff, pins)


def blinded(*, complete=False):
    """One complete square plus open wedges. Withhold before any feature pass."""
    nodes, edges, pins = {}, [], {}
    for i, pairs in enumerate(("abcd",) * 4 if complete else ("abcd", "abc", "abc", "abc")):
        for p in pairs:
            supplier = ("s" if p in "ab" else "t") + str(i)
            lot = ("l" if p in "ac" else "m") + str(i)
            nodes.update({supplier:"supplier", lot:"lot"})
            key = p + str(i)
            edges.append(Edge(key, supplier, "framework_supplier_of", lot,
                              "2001-01-01", "2001-12-31", "2001-01-02", (key,)))
            pins[key] = Provenance(sha256(key.encode()).hexdigest(), "/units/" + key)
    return Snapshot(tuple(Node(k, v, k) for k,v in nodes.items()), tuple(edges), "2001-04-01", pins)
