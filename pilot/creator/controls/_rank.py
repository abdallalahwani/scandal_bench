"""Deterministic, label-free comparison within one bounded opportunity pool."""
from collections import Counter, defaultdict
from hashlib import sha256
import json

SCALE = 10**12


def priority(seed, key):
    """Stable random priority without replacement. Never break ties by truth."""
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("expected unsigned 64-bit seed")
    wire = json.dumps([seed, *key], separators=(",", ":"), ensure_ascii=True)
    return int.from_bytes(sha256(wire.encode("ascii")).digest()[:6], "big")


def spans(values):
    counts = Counter(values)
    out = {}
    first = 1
    for value in sorted(counts, reverse=True):
        out[value] = [first, first + counts[value] - 1]
        first += counts[value]
    return out


def annotate(rows, strata):
    """Leave one unordered pair out. Equal weight per peer pair within stratum."""
    buckets = defaultdict(lambda: defaultdict(list))
    for key, row in rows.items():
        buckets[strata[key]][frozenset(key[::2])].append(key)
    for peers in buckets.values():
        # At most two directions per pair. Twice the pair mean is integral.
        means = {pair: sum(rows[k]["units"] for k in keys) * (2 // len(keys))
                 for pair, keys in peers.items()}
        total = sum(means.values())
        n = len(peers) - 1
        for pair, keys in peers.items():
            other = total - means[pair]
            for key in keys:
                row = rows[key]
                units = row.pop("units")
                row.update(n=n, supported=bool(n), score=units/SCALE,
                           baseline=other/(2*n*SCALE) if n else 0.0,
                           matched=(units*2*n - other)/(2*n*SCALE) if n else None,
                           reason=None if n else "no_exact_peer")
    for method in ("simple", "hub", "random", "score", "matched"):
        ranks = spans(row[method] for row in rows.values() if row[method] is not None)
        for row in rows.values():
            row.setdefault("ranks", {})[method] = ranks.get(row[method])
