"""Private descriptive rank diagnostics for caller-bounded, prefiltered inputs."""

from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from math import isfinite


def _unique(keys, name):
    ordered = {}
    for key in keys:
        if key in ordered:
            raise ValueError(f"duplicate {name} key")
        ordered[key] = None
    return ordered


def _method(candidates, held, entries, common):
    if not isinstance(entries, Mapping):
        raise TypeError("method scores must be a mapping")
    values = {}
    for key, score in entries.items():
        if key not in candidates:
            raise ValueError("score outside candidate universe")
        if key in values:
            raise ValueError("duplicate score key")
        if score is not None and not (
            type(score) is int or (type(score) is float and isfinite(score))
        ):
            raise ValueError("expected finite int, finite float or None")
        values[key] = score

    scored = {key: value for key, value in values.items() if value is not None}
    common.intersection_update(scored)
    ordered = sorted(scored.values())
    n = len(ordered)
    missing = len(candidates) - n
    ranks = []
    scored_targets = unscored_targets = 0
    for key in held:
        if key not in candidates:
            ranks.append({"status": "miss", "best": None, "worst": None,
                          "missing_competitors": None, "worst_possible": None})
        elif key not in scored:
            unscored_targets += 1
            ranks.append({"status": "unscored", "best": None, "worst": None,
                          "missing_competitors": missing - 1, "worst_possible": len(candidates)})
        else:
            scored_targets += 1
            score = scored[key]
            best = 1 + n - bisect_right(ordered, score)
            worst = n - bisect_left(ordered, score)
            ranks.append({"status": "scored", "best": best, "worst": worst,
                          "missing_competitors": missing, "worst_possible": worst + missing})
    return {
        "scored": n,
        "missing_scores": missing,
        "scored_targets": scored_targets,
        "unscored_targets": unscored_targets,
        "ranks": ranks,
    }


def summarize(universe, targets, scores):
    """Return JSON-safe counts and target-order ranks without emitting key IDs.

    Inputs are bounded by the caller. Use generic method names and ordered
    targets. Recovery means candidate generation only. Each method ranks on
    the same universe. Absent and None scores are unknown. For scored targets,
    best and worst are tie bounds among observed scores, and worst_possible
    allows every missing competitor to outrank the target. An unscored target
    could occupy any position. A miss has no position even hypothetically.

    common_scored and common_scored_targets count keys with scores for every
    method (zero if no methods). Neither count restricts the rank universe.
    Higher scores rank first. No accuracy or absent-edge inference is made.
    """
    candidates = _unique(universe, "candidate")
    held = _unique(targets, "target")
    if not isinstance(scores, Mapping):
        raise TypeError("scores must be a mapping")
    if any(type(name) is not str or not name.strip() for name in scores):
        raise ValueError("expected nonempty method names")
    recovered = sum(key in candidates for key in held)
    common = set(candidates) if scores else set()
    methods = {}
    for name in sorted(scores):
        if name in methods:
            raise ValueError("duplicate method name")
        methods[name] = _method(candidates, held, scores[name], common)
    return {
        "total_candidates": len(candidates),
        "total_withheld": len(held),
        "recovered": recovered,
        "missing": len(held) - recovered,
        "common_scored": len(common),
        "common_scored_targets": sum(key in common for key in held),
        "methods": methods,
    }
