"""Independent evidence and removal checks. No plausibility score enters here."""
import json
from ..store import _day

BASE = {"check_competition"}
AFTER = BASE | {"review_common_control"}
VIRTUAL = "@virtual"


def _facts(db, ids, contrary):
    if len(ids) > 512 or VIRTUAL in ids:
        raise ValueError("invalid witness bounds")
    marks = ",".join("?" for _ in ids)
    rows = {row["id"]: row for row in db.execute(
        f"SELECT * FROM edges WHERE id IN ({marks})", tuple(ids))}
    missing = ids - rows.keys()
    if missing and missing <= set(contrary):
        marks = ",".join("?" for _ in missing)
        rows.update((row["id"],row) for row in db.execute(
            f"SELECT * FROM inactive_edges WHERE id IN ({marks})",tuple(missing)))
    if set(rows) != ids:
        raise ValueError("unavailable evidence")
    return rows


def _states(assessment, reasons, ids):
    states = {}
    for stage in ("before", "after", "removed"):
        state = assessment.get("reachability", {}).get(stage, {})
        paths = {tuple(path) for path in state.get("paths", ())}
        if state.get("count") != len(paths) or len(state.get("paths", ())) != len(paths):
            reasons.add("ambiguous_reach")
        for path in paths:
            if not path or path.count(VIRTUAL) != int(stage == "after"):
                reasons.add("invalid_virtual_step")
            ids.update(k for k in path if k != VIRTUAL)
        states[stage] = paths
    if states["before"] or not states["after"] or states["removed"] != states["before"]:
        reasons.add("no_unique_restored_increment")
    return states["after"]


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("duplicate locator field")
    return dict(items)


def _token(value):
    return type(value) is str and bool(value) and value.strip() == value


def _locator(fact):
    try:
        value = json.loads(fact["locator"], object_pairs_hook=_unique)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _check_interval(db, chain, left, right, bids, dates, reasons):
    """Requery evidence even if a stale assessment omitted contrary IDs."""
    first,last = min(dates),max(dates)
    if not db.execute("SELECT 1 FROM meta WHERE key='unresolved' AND value='0'").fetchone():
        reasons.add("unresolved_observations")
    for table in ("edges","inactive_edges"):
        # At each controlled company only the selected fact may apply.
        # At the proposed target no observed competing mandate is safe.
        for company,expected in [(e["target"],e["id"]) for e in chain] + [(right["source"],"")]:
            if db.execute(f"""SELECT 1 FROM {table} WHERE target=? AND id<>?
                    AND relation IN ('controls','registered_psc','reported_share_interest')
                    AND start<=? AND (end IS NULL OR end>=?) LIMIT 1""",
                    (company,expected,last,first)).fetchone():
                reasons.add("conflicting_control_window")
        for i,other in enumerate(db.execute(f"""SELECT * FROM {table}
                WHERE target=? AND relation='bid_for' AND id NOT IN (?,?)
                AND start<=? AND (end IS NULL OR end>=?) LIMIT 257""",
                (left["target"],left["id"],right["id"],last,first))):
            if i == 256:
                reasons.add("incomplete_assessment")
                break
            fields = _locator(other)
            rnd = fields.get("round")
            if _token(rnd) and rnd != bids[0].get("round"):
                continue
            key = fields.get("bid_id")
            if (other["source"] in (left["source"],right["source"]) or not _token(key)
                    or any(key == b.get("bid_id") for b in bids)):
                reasons.add("conflicting_submission")


def _mechanism(db, c, rows, paths, reasons, a_window):
    if c.relation != "controls" or len(c.path) not in (3,4) or c.evidence:
        reasons.add("unrecognized_chain")
        return
    *chain,left,right = (rows[k] for k in c.path)
    cutoff = db.execute("SELECT value FROM meta WHERE key='cutoff'").fetchone()[0]
    current = c.source
    route = [current]
    for edge in chain:
        if edge["source"] != current or edge["relation"] != "controls":
            reasons.add("control_direction")
        current = edge["target"]
        route.append(current)
    if (left["source"] != current or right["source"] != c.target
            or left["target"] != right["target"]
            or left["relation"] != "bid_for" or right["relation"] != "bid_for"):
        reasons.add("wrong_bid_scope")
    route.extend([left["target"],c.target])
    if len(set(route)) != len(route):
        reasons.add("repeated_endpoint")
    bids = [_locator(row) for row in (left,right)]
    if (not all(_token(b.get("bid_id")) and b.get("sole") is True and b.get("competitive") is True
                and _token(b.get("round")) for b in bids)
            or bids[0].get("bid_id") == bids[1].get("bid_id")
            or bids[0].get("round") != bids[1].get("round")):
        reasons.add("independent_submissions_unverified")
    dates = [b.get("submitted") for b in bids]
    capacity = bids[1].get("available_votes_min")
    if type(capacity) not in (int,float) or not 50 < capacity <= 100:
        reasons.add("majority_capacity_unverified")
    if not all(_day(d) and row["start"] <= d <= row["published"] <= cutoff
               for row,d in zip((left,right),dates)):
        reasons.add("contemporaneity_unverified")
    else:
        _check_interval(db,chain,left,right,bids,dates,reasons)
        if right["start"] > min(dates) or (right["end"] and right["end"] < max(dates)):
            reasons.add("capacity_interval_unverified")
        if tuple(a_window or ()) != (min(dates),max(dates)):
            reasons.add("wrong_competition_window")
        for row in chain:
            fields = _locator(row)
            votes = fields.get("votes_min")
            if (type(votes) not in (int,float) or not 50 < votes <= 100
                    or fields.get("direct") is not True or row["start"] >= min(dates)
                    or row["published"] > min(dates)
                    or (row["end"] and row["end"] < max(dates))):
                reasons.add("unverified_voting_window")
    if db.execute("SELECT 1 FROM observed WHERE source=? AND target=?",
                  (c.source,c.target)).fetchone():
        reasons.add("already_observed")
    # A second majority cannot be presumed compatible with an observed one.
    if db.execute("SELECT 1 FROM edges WHERE target=? AND relation='controls'",
                  (c.target,)).fetchone():
        reasons.add("existing_majority")
    # Trace each leg backwards from the left bidder to its controller.
    # The only new step permitted is the proposed controller to right bidder.
    expected = tuple(reversed(c.path[:-2])) + (VIRTUAL,)
    if paths != {expected}:
        reasons.add("wrong_virtual_witness")
    for path in paths:
        if not path or path[-1] != VIRTUAL:
            reasons.add("wrong_virtual_witness")
            continue
        node = left["source"]
        seen = {node}
        for key in path[:-1]:
            if key == VIRTUAL:
                reasons.add("wrong_virtual_witness")
                break
            row = rows[key]
            if (row["target"] != node or row["relation"] != "controls"
                    or row["source"] in seen):
                reasons.add("wrong_virtual_witness")
            node = row["source"]
            seen.add(node)
        if node != c.source:
            reasons.add("wrong_virtual_witness")
    # Two submissions may be within the same official notice. That supplies
    # one premise family, never two independently corroborating documents.
    checked = set()
    units = set()
    for control in chain:
        pin = control["sha256"]
        reads = set(json.loads(control["reads"]))
        if pin in checked or reads & units:
            reasons.add("dependent_control_chain")
        checked.add(pin)
        units.update(reads)
    for bid in (left,right):
        if bid["sha256"] in checked or units.intersection(json.loads(bid["reads"])):
            reasons.add("dependent_control_and_bids")


def evaluate(db, candidate):
    from ..motifs import assess
    a = assess(db,candidate)
    reasons = set(a.get("reasons", ())) | set(a.get("missing", ()))
    ids = set(candidate.path + candidate.evidence)
    for key in ("peer_ids","supporting_ids","counterevidence_ids"):
        ids.update(a.get(key, ()))
    if candidate.motif != "common_control":
        reasons.add("structural_only")
    else:
        if (set(a["before"]) != BASE or set(a["after"]) != AFTER
                or set(a["removed"]) != BASE):
            reasons.add("no_reversible_inquiry")
        if not a.get("alternative","").strip() or not any(x.strip() for x in a.get("discriminators",())):
            reasons.add("no_distinguishing_test")
        paths = _states(a,reasons,ids)
    contrary = set(a.get("counterevidence_ids", ())) | set(a.get("historical_ids", ()))
    ids.update(contrary)
    if contrary:
        reasons.add("unresolved_counterevidence")
    if a.get("truncated"):
        reasons.add("incomplete_assessment")
    rows = _facts(db,ids,contrary)
    if candidate.motif == "common_control":
        _mechanism(db,candidate,rows,paths,reasons,a.get("window"))
    cost = len({r for row in rows.values() for r in json.loads(row["reads"])})
    if cost > 12:
        reasons.add("read_budget")
    ok = float(not reasons)
    return dict(change=ok,quality=ok,reasons=sorted(reasons),assessment=a,
                truncated="incomplete_assessment" in reasons,reads=cost)
