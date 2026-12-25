"""Private post-score join for one bounded, label-blind completion pool."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from hashlib import sha256
from json import dumps
from math import isfinite

MAX_POOL = 100_000
MAX_TARGETS = 128


def _dyad(key):
    if (type(key) is not tuple or len(key) != 3 or key[0] == key[2]
            or not all(type(v) is str and v and v.strip() == v for v in key)):
        raise ValueError("expected distinct canonical directed endpoints and role")
    return tuple(sorted(key[::2]))


def _rank(values, score, total):
    """One target versus a sorted competitor vector, missing values excluded."""
    if score is None:
        return {"status": "unscored", "missing_rivals": total - len(values)}
    best = 1 + len(values) - bisect_right(values, score)
    worst = 1 + len(values) - bisect_left(values, score)
    return dict(status="scored", best=best, worst=worst,
                missing_rivals=total - len(values), worst_possible=worst + total - len(values))


def comparison(pool, scores, targets, excluded, *, methods, complete, shared_source=False):
    """pool maps triple to a pre-score stratum. scores maps triple to method values.

    excluded contains every masked unordered pair. Hidden keys never go to a
    ranker. Only aggregate counts and target-order rank ranges leave this join.
    """
    if complete is not True:
        return dict(status="truncated", performance_available=False)
    if not (len(pool) <= MAX_POOL and len(targets) <= MAX_TARGETS):
        raise ValueError("comparison limit")
    if (not methods or len(set(methods)) != len(methods) or len(methods) > 16
            or any(type(m) is not str or not m.strip() for m in methods)):
        raise ValueError("invalid method declaration")
    if set(pool) != set(scores) or len(set(targets)) != len(targets):
        raise ValueError("unequal pools or repeated targets")
    if any(_dyad(k) not in excluded for k in targets):
        raise ValueError("incomplete exclusion set")
    columns = {m: [] for m in methods}
    strata = defaultdict(list)
    common = 0
    digest = sha256()
    for k in sorted(pool):
        pair = _dyad(k)
        digest.update(dumps(k, separators=(",", ":")).encode() + b"\n")
        row = scores[k]
        if set(row) != set(columns):
            raise ValueError("inconsistent method coverage")
        for m, value in row.items():
            if value is None:
                continue
            if type(value) is not int and not (type(value) is float and isfinite(value)):
                raise ValueError("non-finite or malformed score")
            columns[m].append(value)
        common += all(v is not None for v in row.values())
        if pair not in excluded and pool[k] is not None:
            strata[k[1], pool[k]].append(k)
    summary = dict(generated=len(pool), selected=len(targets), common_scored=common,
                   pool_sha256=digest.hexdigest(), performance_available=False,
                   missing_scores={m: len(pool)-len(vals) for m, vals in columns.items()})
    if not targets or not pool:
        status = "no_eligible_target" if not targets else (
            "infeasible_shared_source" if shared_source else "empty_pool")
        if status == "empty_pool":
            summary.update(recovered=0, generation_misses=len(targets),
                           paired_targets=0, comparable_targets=0,
                           details=[dict(status="generation_miss") for _ in targets])
        return dict(summary, status=status)
    for values in columns.values():
        values.sort()
    details = []
    recovered = paired = comparable = 0
    cache = {}
    for k in targets:
        if k not in pool:
            details.append(dict(status="generation_miss"))
            continue
        recovered += 1
        group = k[1], pool[k]
        peers = strata.get(group, ())
        paired += bool(peers)
        if group not in cache:
            common_keys = [p for p in peers if all(v is not None for v in scores[p].values())]
            cache[group] = {m: sorted(scores[p][m] for p in common_keys) for m in methods}
        ref = cache[group]
        n = len(ref[methods[0]])
        supported = bool(n and all(v is not None for v in scores[k].values()))
        comparable += supported
        # Full-pool tie bounds include the focal key already. Remove it once
        # from the tied count, never from the strictly-better count.
        overall = {}
        for m, values in columns.items():
            score = scores[k][m]
            rank = _rank(values, score, len(pool))
            if score is not None:
                rank["worst"] -= 1
                rank["worst_possible"] -= 1
            else:
                rank["missing_rivals"] -= 1
            overall[m] = rank
        details.append(dict(status="paired" if supported else "unsupported",
                            peers=len(peers), common_peers=n, overall=overall,
                            paired={m: _rank(ref[m], scores[k][m], n)
                                    for m in methods} if supported else None))
    summary.update(status="complete", recovered=recovered, generation_misses=len(targets)-recovered,
                   paired_targets=paired, comparable_targets=comparable,
                   performance_available=bool(comparable), details=details)
    return summary
