"""Private G2 evidence review. Discovery owns ordering, coverage and truncation."""
import json
from math import isfinite

from . import _lookup
from ._evidence import collect, day, token
from ._report import render, shortlist
from ._text import MAX_BYTES

__all__ = ["explain", "shortlist"]

STAGES = ("before", "after", "removed")
VIRTUAL = "@virtual"


def _preflight(value, remaining=MAX_BYTES, depth=0):
    """Limit allocations before key sorting, string escaping or tuple conversion."""
    if depth > 16 or remaining < 1:
        raise ValueError("excessive JSON depth or size")
    remaining -= 1
    if type(value) is str:
        if len(value) > remaining:
            raise ValueError("oversized JSON string")
        return remaining - len(value)
    if type(value) in (dict, tuple, list):
        if len(value) > min(2048, remaining):
            raise ValueError("oversized JSON collection")
        if type(value) is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError("invalid JSON key")
                remaining = _preflight(key, remaining, depth + 1)
                remaining = _preflight(item, remaining, depth + 1)
        else:
            for item in value:
                remaining = _preflight(item, remaining, depth + 1)
    elif type(value) is int:
        if value.bit_length() > 256:
            raise ValueError("oversized JSON integer")
    elif value is not None and type(value) not in (bool, float):
        raise ValueError("invalid JSON value")
    return remaining


def _copy(data):
    """Bound and detach owner-supplied JSON, normalizing tuples to arrays."""
    if type(data) is not dict:
        raise ValueError("expected a JSON object")
    _preflight(data)
    parts = []
    left = MAX_BYTES
    for chunk in json.JSONEncoder(allow_nan=False, sort_keys=True).iterencode(data):
        left -= len(chunk)
        if left < 0:
            raise ValueError("oversized record")
        parts.append(chunk)
    return json.loads("".join(parts))


def _labels(values):
    if type(values) is not list or len(values) > 256:
        raise ValueError("expected a bounded list")
    return list(map(token, values))


def _trace(assessment):
    trace = assessment.get("reachability")
    if trace is None:
        return {}, []
    if type(trace) is not dict or set(trace) != set(STAGES):
        raise ValueError("incomplete reach trace")
    stages, references = {}, {}
    for stage in STAGES:
        state = trace[stage]
        if type(state) is not dict or type(state.get("count")) is not int:
            raise ValueError("invalid reach count")
        paths = state.get("paths")
        if type(paths) is not list or len(paths) != state["count"] or len(paths) > 128:
            raise ValueError("inconsistent reach count")
        rows = set()
        for path in paths:
            keys = tuple(_labels(path))
            if not keys or len(set(keys)) != len(keys) or keys in rows:
                raise ValueError("empty or repeated reach witness")
            if VIRTUAL in keys and stage != "after":
                raise ValueError("virtual role outside the hypothetical view")
            rows.add(keys)
            references.update(dict.fromkeys(k for k in keys if k != VIRTUAL))
        stages[stage] = rows
    return stages, list(references)


def _scores(ctrl, link):
    for field in ("source", "relation", "target"):
        if ctrl.get(field, link[field]) != link[field]:
            raise ValueError("controls for a different proposal")
    if type(ctrl.get("n")) is not int or ctrl["n"] < 0:
        raise ValueError("invalid peer denominator")
    for key in ("score", "simple", "hub", "random", "baseline", "matched"):
        value = ctrl.get(key)
        if value is None and not ctrl["n"] and key in ("baseline", "matched"):
            continue
        if type(value) not in (int, float) or not isfinite(value):
            raise ValueError("invalid control score")
    if not ctrl["n"] and ctrl.get("matched") is not None:
        raise ValueError("no matched comparison without peers")


def explain(db, candidate, *, controls, evaluation, metrics=None):
    """Format one assessed witness using only primary-key inventory lookups."""
    ctrl, ev = _copy(controls), _copy(evaluation)
    metrics = _copy(metrics) if metrics is not None else {}
    a = ev.get("assessment")
    if type(a) is not dict:
        raise ValueError("missing assessment")
    link = dict(source=token(candidate.source), relation=token(candidate.relation),
                target=token(candidate.target), as_of=_lookup.cutoff(db))
    _scores(ctrl, link)
    window = a.get("window")
    if window is not None:
        if (type(window) is not list or len(window) != 2
                or not day(window[0]) <= day(window[1]) <= link["as_of"]):
            raise ValueError("invalid event window")
    link["event_window"] = window
    stages, reach_ids = _trace(a)
    groups = {field: _labels(a.get(field, []))
              for field in ("peer_ids", "supporting_ids", "counterevidence_ids", "historical_ids")}
    groups["reach"] = reach_ids
    facts, budget, cues = collect(candidate, groups, link["as_of"], lambda k: _lookup.fact(db, k))
    nodes = _lookup.entities(db, facts)
    _lookup.validate(db, nodes, facts, link)
    cues["degree_one"] = [key for key, node in nodes.items() if node["degree"] == 1]
    cues["common_neighbors"] = ctrl["simple"]
    if any(not f["active"] and set(f["roles"]) - {"counterevidence_ids", "historical_ids"} for f in facts):
        raise ValueError("inactive edge in active evidence")
    if any("reads" in row and row["reads"] != budget["distinct"] for row in (metrics, ev)):
        raise ValueError("discovery and cited read counts disagree")

    reasons = []
    if cues["outside_window"]:
        reasons.append("historical_rights_unresolved")
    missing = _labels(a.get("missing", []))
    for row in (ev, metrics, a):
        reasons.extend(_labels(row.get("reasons", [])))
    reasons.extend(_labels(ev.get("pipeline_reasons", [])))
    reasons.extend(missing)
    inquiry = {key: _labels(a.get(key, [])) for key in STAGES}
    restored = (bool(stages) and a["reachability"]["before"] == a["reachability"]["removed"]
                and set(inquiry["before"]) == set(inquiry["removed"]))
    added = stages["after"] - stages["before"] if stages else set()
    if (not restored or not added or not stages["before"] <= stages["after"]
            or any(VIRTUAL not in path for path in added)):
        reasons.append("no_reversible_reach")
    if (set(inquiry["before"]) != set(inquiry["removed"])
            or not set(inquiry["before"]) < set(inquiry["after"])):
        reasons.append("no_reversible_inquiry")
    if not a.get("alternative") or not a.get("discriminators"):
        reasons.append("missing_alternative_test")
    if not budget["within_limit"]:
        reasons.append("read_budget")
    if ctrl["n"] < 3:
        reasons.append("insufficient_peers")
    elif ctrl["matched"] <= 0:
        reasons.append("no_margin")
    if len(candidate.path) < 3 or candidate.motif != "common_control":
        reasons.append("structural_only")
    if len({f["sha256"] for f in facts if "path" in f["roles"]}) < 2:
        reasons.append("single_source")
    label = token(candidate.motif)
    path = facts[:len(candidate.path)]
    if label in ("signed_control", "award_control", "buyer_control"):
        buyer = label == "buyer_control"
        role = "contracted_with" if buyer else "supplier_of"
        if (len(path) not in (3, 4) or link["relation"] != "controls"
                or any(f["relation"] != "controls" or f["source"] != f["traversal"][0]
                       for f in path[:-2])
                or any(f["relation"] != role for f in path[-2:])
                or path[-2]["source" if buyer else "target"] != path[-1]["source" if buyer else "target"]):
            raise ValueError("diagnostic path contradicts declared transaction role")
        label = ("Signed contract diagnostic only" if buyer else "Active award diagnostic only")
    if candidate.motif == "common_control":
        *prefix, left, right = path
        if (len(prefix) not in (1, 2) or link["relation"] != "controls"
                or any(f["relation"] != "controls" or f["source"] != f["traversal"][0] for f in prefix)
                or left["relation"] != "bid_for" or right["relation"] != "bid_for"
                or left["target"] != right["target"] or right["source"] != candidate.target
                or nodes[left["target"]]["kind"] != "lot"
                or any(nodes[f["source"]]["kind"] != "company" for f in prefix + [left, right])):
            raise ValueError("invalid directed control and bid witness")
        expected = tuple(reversed(candidate.path[:-2])) + (VIRTUAL,)
        if (set(inquiry["before"]) != {"check_competition"}
                or set(inquiry["after"]) != {"check_competition", "review_common_control"}):
            reasons.append("no_reversible_inquiry")
        if added != {expected} or stages["before"]:
            reasons.append("unverified_increment")
        if not window:
            reasons.append("submission_time_unverified")
        if window and any(edge["start"] >= window[0] or edge["published"] > window[0]
               for edge in prefix):
            reasons.append("prior_control_unverified")
    if ("missing" not in a or "reasons" not in a or "reasons" not in ev
            or a.get("truncated") is not False or ev.get("truncated") is not False
            or metrics.get("truncated", False) is not False):
        reasons.append("incomplete_assessment")
    for field in ("change", "quality"):
        if type(ev.get(field)) not in (int, float) or not 0 <= ev[field] <= 1:
            raise ValueError("invalid evaluation")
        if ev[field] != 1:
            reasons.append("unsupported_inference")

    if not all(k in a for k in ("peer_ids", "supporting_ids", "counterevidence_ids", "historical_ids")):
        reasons.append("incomplete_evidence_inventory")
    record = dict(scope="host_only", status="Rejected" if reasons else "For private review",
                  cutoff=link["as_of"], motif=token(candidate.motif), label=label, facts=facts, nodes=nodes,
                  diff=dict(add=link, remove=link.copy(), hypothetical=True),
                  reasons=list(dict.fromkeys(reasons)), missing=missing, inquiry=inquiry,
                  reachability=a.get("reachability"), restored=restored if stages else None,
                  added_paths=[list(path) for path in sorted(added)] if stages else None,
                  counterevidence_ids=groups["counterevidence_ids"], historical_ids=groups["historical_ids"],
                  alternative=a.get("alternative"),
                  discriminators=_labels(a.get("discriminators", [])), shortcut_cues=cues,
                  budget=budget, controls=ctrl, evaluation=ev, metrics=metrics)
    record["text"] = render(record)
    return _copy(record)
