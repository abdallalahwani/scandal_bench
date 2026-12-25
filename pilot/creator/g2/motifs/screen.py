"""One hypothetical majority-vote edge, never a registry observation."""
from datetime import date
import json

from .reach import contrast, Incomplete
from .walk import PATTERNS

MAX_FACTS = 128
RELATED = ("controls", "registered_psc", "reported_share_interest")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate locator key")
    return result


def _fields(row):
    try:
        value = json.loads(row["locator"], object_pairs_hook=_unique)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _text(value):
    return isinstance(value, str) and bool(value) and value.strip() == value


def _day(value):
    try:
        return _text(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _majority(value):
    return type(value) in (float, int) and 50 < value <= 100


def _path(db, c):
    rule = next((p for p in PATTERNS if p.motif == c.motif), None)
    if (not rule or c.relation != "controls" or len(c.path) not in (3, 4)
            or c.evidence or len(set(c.path)) != len(c.path)):
        raise ValueError("invalid motif")
    rows = [db.execute("SELECT * FROM edges WHERE id=?", (k,)).fetchone() for k in c.path]
    if not all(rows):
        raise ValueError("unavailable path")
    left, right = rows[-2:]
    chain = [c.source]
    for edge in rows[:-2]:
        if edge["source"] != chain[-1] or edge["relation"] != "controls":
            raise ValueError("control leg")
        chain.append(edge["target"])
    a, b = ("target","source") if rule.outgoing else ("source","target")
    if (left[a] != chain[-1] or right[a] != c.target or left[b] != right[b]
            or left["relation"] != rule.relation or right["relation"] != rule.relation):
        raise ValueError("event leg")
    chain.extend((left[b], c.target))
    if len(set(chain)) != len(chain):
        raise ValueError("non-simple path")
    for i, node in enumerate(chain):
        kind = db.execute("SELECT kind FROM nodes WHERE id=?", (node,)).fetchone()[0]
        if kind != (rule.anchor if i == len(chain)-2 else "company"):
            raise ValueError("incompatible endpoint")
    return rows, chain


def _bids(rows, cutoff, reasons):
    a, b = (_fields(r) for r in rows)
    if not all(_text(x.get("bid_id")) for x in (a,b)) or a["bid_id"] == b["bid_id"]:
        reasons.add("distinct_bids_unverified")
    if not _text(a.get("round")) or a.get("round") != b.get("round"):
        reasons.add("round_unverified")
    if not all(x.get("sole") is True and x.get("competitive") is True for x in (a,b)):
        reasons.add("separate_competition_unverified")
    if not _majority(b.get("available_votes_min")):
        reasons.add("voting_capacity_unverified")
    dates = [x.get("submitted") for x in (a,b)]
    if not all(_day(d) and r["start"] <= d <= r["published"] <= cutoff
               for r, d in zip(rows, dates)):
        reasons.add("submission_time_unverified")
        return None
    if rows[1]["start"] > min(dates) or (rows[1]["end"] and rows[1]["end"] < max(dates)):
        reasons.add("capacity_interval_unverified")
    return min(dates), max(dates)


def _competing(db, pair, window, reasons, contrary, historical):
    selected = {row["id"] for row in pair}
    participants = {row["source"] for row in pair}
    bid_ids = {x for row in pair if _text(x := _fields(row).get("bid_id"))}
    rnd = _fields(pair[0]).get("round")
    for table in ("edges", "inactive_edges"):
        query = f"""SELECT * FROM {table} WHERE target=? AND relation='bid_for'
                    AND start<=? AND (end IS NULL OR end>=?) LIMIT ?"""
        for n, row in enumerate(db.execute(query, (pair[0]["target"],window[1],window[0],MAX_FACTS+1))):
            if n == MAX_FACTS:
                raise Incomplete("submission_rows")
            if row["id"] in selected:
                continue
            fields = _fields(row)
            if _text(fields.get("round")) and fields["round"] != rnd:
                continue
            key = fields.get("bid_id")
            if row["source"] in participants or not _text(key) or key in bid_ids:
                reasons.add("ambiguous_submission")
                (historical if table == "inactive_edges" else contrary).add(row["id"])



def _valid(row, window):
    meta = _fields(row)
    return (_majority(meta.get("votes_min")) and meta.get("direct") is True
            and window and row["start"] < window[0] and row["published"] <= window[0]
            and (row["end"] is None or row["end"] >= window[1]))


def _branches(db, rows, chain, window, reasons, extra, historical):
    """Audit both branches, including alternate controllers outside displayed steps."""
    cache = {}
    def incoming(node):
        if node in cache:
            return cache[node]
        found = []
        for table in ("edges", "inactive_edges"):
            query = f"""SELECT * FROM {table} WHERE target=? AND relation IN (?,?,?)
                         ORDER BY relation,source LIMIT ?"""
            for k,r in enumerate(db.execute(query, (node, *RELATED, MAX_FACTS + 1))):
                if k >= MAX_FACTS:
                    raise Incomplete("control_rows")
                if table == "inactive_edges" and (not window or (
                        r["start"] > window[1] or (r["end"] and r["end"] < window[0]))):
                    continue
                if r["id"] not in {x["id"] for x in rows}:
                    (extra if table == "edges" else historical).add(r["id"])
                    if len(extra) + len(historical) > MAX_FACTS:
                        raise Incomplete("control_rows")
                if table == "inactive_edges":
                    reasons.add("historical_rights_unresolved")
                    continue
                if r["relation"] != "controls":
                    reasons.add("other_rights_unresolved")
                    continue
                if not _valid(r, window):
                    reasons.add("voting_rights_or_timing_unverified")
                found.append((r["source"],r["id"]))

        if len(found) > 1:
            reasons.add("ambiguous_majority")
        cache[node] = found
        return found

    if incoming(chain[-1]):
        reasons.add("existing_majority")
    return contrast(chain[-3], chain[-1], chain[0], chain[-1], incoming)


def assess(db, candidate):
    rows, chain = _path(db, candidate)
    reasons, extra, contrary = set(), set(), set()
    before = ["check_competition"] if candidate.motif == "common_control" else ["check_contract_scope"]
    reach = {s: {"count": 0, "paths": []} for s in ("before","after","removed")}
    cutoff = db.execute("SELECT value FROM meta WHERE key='cutoff'").fetchone()[0]
    if not db.execute("SELECT 1 FROM meta WHERE key='unresolved' AND value='0'").fetchone():
        reasons.add("unresolved_observations")
    window = None
    truncated = False
    if db.execute("SELECT 1 FROM observed WHERE source=? AND target=?",
                  (candidate.source, candidate.target)).fetchone():
        reasons.add("observed_dyad")
    if candidate.motif != "common_control":
        reasons.update(("separate_bids_unverified","submission_time_unverified","voting_capacity_unverified"))
    else:
        window = _bids(rows[-2:], cutoff, reasons)
    seen, pins = set(), set()
    for i,r in enumerate(rows):
        units = set(json.loads(r["reads"]))
        if units & seen or r["sha256"] in pins:
            reasons.add("dependent_sources")
        if i < len(rows)-2:
            seen.update(units)
            pins.add(r["sha256"])
            if not _valid(r,window):
                reasons.add("voting_rights_or_timing_unverified")
    if len(set().union(*(json.loads(r["reads"]) for r in rows))) > 12:
        reasons.add("read_budget")
    historical = set()
    try:
        if window:
            _competing(db, rows[-2:], window, reasons, contrary, historical)
        traces = _branches(db, rows, chain, window, reasons, extra, historical)
    except Incomplete as exc:
        reasons.add(str(exc))
        truncated |= str(exc) in ("control_depth","control_rows","control_nodes","submission_rows")
    if truncated:
        reasons.add("incomplete_assessment")
    if extra:
        ids = list(extra)
        reads = {u for r in rows for u in json.loads(r["reads"])}
        for key in ids:
            reads.update(json.loads(db.execute("SELECT reads FROM edges WHERE id=?", (key,)).fetchone()[0]))
        if len(reads)>12:
            reasons.add("read_budget")
    if not reasons:
        for state, trace in traces.items():
            paths = [list(a + b[::-1]) for k,(a,b) in zip(trace["controllers"],trace["paths"]) if k==candidate.source]
            reach[state] = dict(count=len(paths),paths=paths)
    basis = {"common_control":"named_bid", "signed_control":"active_award_only",
             "buyer_control":"signed_contract"}[candidate.motif]
    return dict(basis=basis, before=before, after=before + ([] if reasons else ["review_common_control"]),
                removed=before.copy(), reachability=reach, reasons=sorted(reasons),
                missing=sorted(reasons), truncated=truncated, window=window,
                historical_ids=sorted(historical), supporting_ids=sorted(extra), counterevidence_ids=sorted(contrary | historical), peer_ids=[],
                alternative="Separate teams can prepare independent bids under disclosed common control.",
                discriminators=["Check dated voting rights and bidder independence declarations.",
                                "Compare bid authors, authorization records and information barriers."])
