"""G2 retained search checks, independent of the generator and scoring code."""
from collections import Counter
from hashlib import sha256
import json
from math import isfinite

from .evidence import require, common_delta, day
from .coverage import check_work, aggregates


def _packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _count(n):
    require(type(n) is int and n >= 0, "invalid count")
    return n


def _rows(db, query, args=()):
    cur = db.execute(query, args)
    columns = [d[0] for d in cur.description]
    for row in cur:
        yield dict(zip(columns, row, strict=True))


def logical(db, replay):
    """Stream the complete ordered tables, including records outside the top."""
    triple = "source,relation,target"
    key = triple + ",motif,path,evidence"
    for table, fields in (("roles", "source_kind,relation,target_kind"),
                          ("inactive_edges", "id"), ("proposals", triple), ("partitions", "part"),
                          ("nodes", "id"), ("edges", "id"), ("observed", "source,target"),
                          ("witnesses", key), ("scores", triple), ("decisions", key)):
        h = sha256()
        for row in db.execute(f"SELECT * FROM {table} ORDER BY {fields}"):
            h.update((_packed(tuple(row)) + "\n").encode())
        require(h.hexdigest() == replay[table], table + " digest")


    require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prefix_work'")
            .fetchone() and "prefix_work" in replay, "prefix replay missing")
    h = sha256()
    for row in db.execute("SELECT * FROM prefix_work ORDER BY part,motif,anchor,controller,prefix"):
        h.update((_packed(tuple(row)) + "\n").encode())
    require(h.hexdigest() == replay["prefix_work"], "prefix digest")
    h = sha256()
    for row in db.execute("SELECT reason,candidate FROM rejections ORDER BY reason,candidate"):
        h.update((_packed(tuple(row)) + "\n").encode())
    require(h.hexdigest() == replay["rejections"], "rejection digest")


def partitions(db, report, parts):
    require(1 <= _count(parts) <= 4096 and len(report["partitions"]) == parts and
            _count(report["replay"]["parts"]) == parts, "partition domain")
    for part, blob in db.execute("SELECT part,candidate FROM rejections"):
        candidate = json.loads(blob)
        edge = db.execute("SELECT source,relation,target FROM edges WHERE id=?",
                          (candidate["path"][-1],)).fetchone()
        require(edge and edge[1] in ("contracted_with","supplier_of","bid_for"), "rejected anchor")
        anchor = edge[0] if edge[1] == "contracted_with" else edge[2]
        require(int(sha256(anchor.encode()).hexdigest()[:8],16) % (2**31) % parts == part,
                "rejected owner")
    counts = Counter()
    rejected = dict(db.execute("SELECT part,count(*) FROM rejections GROUP BY part"))
    for i, (stored, p) in enumerate(zip(db.execute("SELECT part,stats FROM partitions ORDER BY part"),
                                         report["partitions"], strict=True)):
        require(stored[0] == _count(p["part"]) == i and
                stored[1] == _packed(p), "partition row")
        require(_count(p["emitted"]) == sum(_count(p[k]) for k in
                ("accepted", "duplicates", "rejected")), "partition conservation")
        require(p["rejected"] == rejected.pop(i, 0), "rejections")
        require(p["complete"] is True and p["work"].get("complete") == 1 and
                not p["work"].get("truncated"), "partial partition")
        counts.update({k: p[k] for k in ("accepted", "duplicates", "rejected", "emitted")})
    require(not rejected, "unassigned rejections")
    require(dict(db.execute("SELECT reason,count(*) FROM rejections GROUP BY reason"))
            == report["rejected"], "rejection reasons")
    require(counts["accepted"] == db.execute("SELECT count(*) FROM witnesses").fetchone()[0],
            "accepted witnesses")
    return dict(counts)


def reversal(a, available):
    """Require a reversible added inquiry and path using exactly one virtual step."""
    before, after, removed = (set(a[k]) for k in ("before", "after", "removed"))
    require(before == removed == {"check_competition"} and after == before | {"review_common_control"} and not a["missing"]
            and a["alternative"] and a["discriminators"], "inquiry contrast")
    states = []
    for step in ("before", "after", "removed"):
        state = a["reachability"][step]
        paths = {tuple(path) for path in state["paths"]}
        require(len(paths) == len(state["paths"]) == _count(state["count"]), "path count")
        for path in paths:
            require(len(path) >= 2 and set(path) - {"@virtual"} <= available and
                    path.count("@virtual") <= int(step == "after"), "path evidence")
        states.append(paths)
    old, new, restored = states
    require(not old and not restored and len(new) == 1 and old < new and all("@virtual" in p for p in new-old),
            "reach contrast")
    return new-old


def _top(db, row, shown):
    c = {k: row[k] for k in ("source", "relation", "target", "motif")}
    c.update(path=json.loads(row["path"]), evidence=json.loads(row["evidence"]))
    require(_packed(c) == _packed(shown["candidate"]), "rank identity")
    key = (c["source"], c["relation"], c["target"])
    ctrl = next(_rows(db, "SELECT * FROM scores WHERE source=? AND relation=? AND target=?", key))
    positive = row["eligible"] == 1
    require(_packed(ctrl) == _packed(shown["controls"]), "score")
    require(not positive or (_count(ctrl["n"]) >= 3
            and isfinite(ctrl["matched"]) and ctrl["matched"] == row["margin"] > 0), "support")
    metrics = json.loads(row["metrics"])
    ev = json.loads(row["evaluation"])
    require(bool(metrics["reasons"]) != positive and
            (not positive or (not ev["reasons"] and ev["change"] and ev["quality"]))
            and _packed(metrics) == _packed(shown["metrics"]), "evaluation")
    a = ev["assessment"]
    keys = set(c["path"] + c["evidence"])
    require(len(keys) == len(c["path"]) + len(c["evidence"]), "duplicate citation")
    for group in ("peer_ids", "counterevidence_ids", "supporting_ids", "historical_ids"):
        keys.update(a.get(group, ()))
    if not positive:
        for state in a["reachability"].values():
            for path in state["paths"]:
                keys.update(set(path) - {"@virtual"})
    require(0 < len(keys) <= 128 and "@virtual" not in keys, "citation set")
    facts = {k: next(_rows(db, "SELECT * FROM edges WHERE id=?", (k,)), None) for k in keys}
    for k in keys:
        if facts[k] is None and not positive and k not in c["path"]:
            facts[k] = next(_rows(db, "SELECT * FROM inactive_edges WHERE id=?", (k,)), None)
    require(all(facts.values()), "unresolved evidence")
    if positive:
        changes = reversal(a, keys)
        require(len(changes) == metrics["added_paths"] and
                tuple(reversed(c["path"][:-2])) + ("@virtual",) in changes, "increment")
    display = shown["explanation"]
    cited = display["facts"]
    require(len(cited) == len(keys) and {v["id"] for v in cited} == keys, "cited keys")
    for f in cited:
        for field, v in facts[f["id"]].items():
            if field == "reads":
                v = json.loads(v)
            require(f[field] == v, "citation " + field)
    require(set(display["reasons"]) >= set(metrics["reasons"]), "omitted veto")
    units = {u for e in facts.values() for u in json.loads(e["reads"])}
    docs = {facts[k]["sha256"] for k in c["path"]}
    require(len(units) == row["reads"] == metrics["reads"] == display["budget"]["distinct"]
            and sorted(units) == sorted(display["budget"]["units"]) and
            len(docs) == row["documents"] == metrics["documents"], "source budget")
    require(not positive or (len(units) <= 12 and len(docs) >= 2), "read cap")
    control, left, right = c["path"][:-2], facts[c["path"][-2]], facts[c["path"][-1]]
    require(c["relation"] == "controls" and len(control) in (1, 2), "proposal shape")
    at = key[0]
    for k in control:
        require(facts[k]["relation"] == "controls" and facts[k]["source"] == at, "orientation")
        at = facts[k]["target"]
    if positive:
        _window([facts[k] for k in control],left,right)
        require(changes == common_delta(db,key[0],at,key[2]), "unverified reach")
    reverse = c["motif"] == "buyer_control"
    role = {"common_control": "bid_for", "signed_control": "supplier_of",
            "award_control": "supplier_of", "buyer_control": "contracted_with"}[c["motif"]]
    source, anchor = ("target", "source") if reverse else ("source", "target")
    require(left["relation"] == right["relation"] == role and left[anchor] == right[anchor]
            and left[source] == at and right[source] == key[2], "event signature")
    require(not positive or role == "bid_for", "diagnostic promoted")
    chain = [key[0]]
    for k in c["path"]:
        pair = {facts[k]["source"], facts[k]["target"]}
        require(len(pair) == 2 and chain[-1] in pair, "path")
        chain.append((pair - {chain[-1]}).pop())
    require(len(set(chain)) == len(chain) and chain[-1] == key[-1] and
            len(chain)-1 == row["depth"] == metrics["depth"] >= 2, "simple path")
    return len(units)


def reconcile(db, report, parts, top):
    """Reject partial results. Check identities, counts, top ordering and citations."""
    require(report["truncated"] is False and not report["scoring"].get("truncated")
            and not report["contrasts"].get("truncated"), "incomplete")
    replay = report["replay"]
    require(1 <= _count(top) <= 20 and [_count(replay[k]) for k in
            ("top", "seed", "minimum_peers", "maximum_reads")] == [top, 0, 3, 12], "settings")
    p = partitions(db, report, parts)
    counts = report["counts"]
    for name in ("nodes", "edges", "partitions", "rejections", "witnesses", "proposals"):
        require(_count(counts[name]) == db.execute(f"SELECT count(*) FROM {name}").fetchone()[0],
                "count " + name)
    require(counts["witnesses"] == counts["proposals"] + _count(counts["alternate_witnesses"])
            == report["contrasts"].get("assessed", 0), "assessment coverage")
    triple = "source,relation,target"
    for left, right, cols in (("witnesses", "proposals", triple), ("proposals", "scores", triple),
                              ("witnesses", "decisions", triple+",motif,path,evidence")):
        for x, y in ((left, right), (right, left)):
            require(not db.execute(f"SELECT {cols} FROM {x} EXCEPT SELECT {cols} FROM {y} LIMIT 1")
                    .fetchone(), "coverage " + x)
    require(db.execute("SELECT count(*) FROM scores").fetchone()[0] == counts["proposals"],
            "score multiplicity")
    require(not db.execute("SELECT 1 FROM proposals JOIN observed USING(source,target) LIMIT 1")
            .fetchone(), "observed shortcut")
    logical(db, replay)
    check_work(db, report["partitions"])
    population = aggregates(db, report)
    require(report["coverage"]["procurement_companies"] == population["procurement_companies"],
            "procurement population")
    eligible = db.execute("SELECT count(*) FROM (SELECT DISTINCT source,relation,target "
                          "FROM decisions WHERE eligible=1)").fetchone()[0]
    require(_count(counts["eligible"]) == eligible and
            _count(counts["returned"]) == min(eligible, top), "rank size")
    result = dict(partitions=parts, funnel=p, eligible=eligible, population=population)
    for flag, field in ((1, "ranked"), (0, "near_misses")):
        # Reconstruct the top from raw decisions. Exclude vetoes for any
        # triple with a qualifying alternate. Never consume qualified.
        rows = _rows(db, """SELECT d.* FROM decisions d WHERE d.eligible=? AND
            (d.eligible OR NOT EXISTS (SELECT 1 FROM decisions v WHERE
             (v.source,v.relation,v.target)=(d.source,d.relation,d.target) AND v.eligible=1))
            ORDER BY json_array_length(metrics,'$.reasons'), documents DESC,
            json_extract(metrics,'$.increment') DESC,depth DESC,reads,margin DESC,
            source,relation,target,motif,path,evidence""", (flag,))
        best = {}
        for row in rows:
            key = (row["source"], row["relation"], row["target"])
            best.setdefault(key, row)
            if len(best) == top:
                break
        require(len(best) == len(report[field]), "shortlist size")
        result[field] = [_top(db, row, got) for row, got in
                         zip(best.values(), report[field], strict=True)]
    result["events"] = _events(db,report,top)
    return result


def _events(db, report, top):
    """Group the ordered raw decisions by lot and round, before triple deduplication."""
    seen = Counter()
    selected = {}
    for row in _rows(db, """SELECT d.*,e.target AS lot_key,e.locator AS pointer
            FROM decisions d JOIN edges e ON e.id=json_extract(d.path,'$[#-1]')
            WHERE d.motif='common_control' AND json_valid(e.locator)
            ORDER BY d.eligible DESC,json_array_length(metrics,'$.reasons'),documents DESC,
            json_extract(metrics,'$.increment') DESC,depth DESC,d.reads,margin DESC,
            d.source,d.relation,d.target,motif,path,evidence"""):
        x = json.loads(row["pointer"])
        key = (x.get("ocid") or row["lot_key"], x.get("lot"), x.get("round"))
        seen[key] += 1
        if len(selected) < top:
            selected.setdefault(key,row)
    require(len(seen) == _count(report["counts"]["bid_events_reviewed"])
            and len(selected) == len(report["event_review"]), "bid event count")
    for (key,row),shown in zip(selected.items(),report["event_review"],strict=True):
        require(list(key) == shown["event"] and _count(shown["witnesses"]) == seen[key],
                "event alternatives")
        _top(db,row,shown)
    return len(seen)


def _window(controls,left,right):
    bids = [json.loads(e["locator"]) for e in (left,right)]
    dates = [day(b["submitted"]) for b in bids]
    first, last = min(dates), max(dates)
    for e,b,d in zip((left,right),bids,dates,strict=True):
        require(b["sole"] is True and b["competitive"] is True and
                all(isinstance(b[k],str) and b[k].strip() for k in ("round","bid_id"))
                and e["start"] <= d <= e["published"], "undocumented bid")
    require(bids[0]["round"] == bids[1]["round"] and bids[0]["bid_id"] != bids[1]["bid_id"],
            "distinct submissions")
    cap = bids[1].get("available_votes_min")
    require(type(cap) in (float,int) and 50 < cap <= 100 and right["start"] <= first
            and (right["end"] is None or right["end"] >= last), "capacity")
    pins = {left["sha256"],right["sha256"]}
    units = set(json.loads(left["reads"])+json.loads(right["reads"]))
    for e in controls:
        p = json.loads(e["locator"])
        v = p.get("votes_min")
        require(p.get("direct") is True and type(v) in (int,float) and 50 < v <= 100 and
                e["start"] < first and e["published"] <= first and
                (e["end"] is None or e["end"] >= last), "control timing")
        require(e["sha256"] not in pins and units.isdisjoint(json.loads(e["reads"])),
                "dependent support")
        pins.add(e["sha256"])
        units.update(json.loads(e["reads"]))
