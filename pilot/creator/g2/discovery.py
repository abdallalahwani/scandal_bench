"""Disk-backed research discovery. The graph is never changed by a proposal."""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import json
import math
import sqlite3
import time

from .checks import check_work, claim, domain, premise_errors
from .schema import Candidate, Role, Source, packed, partition_key


DDL = """
CREATE TABLE partitions(part INTEGER PRIMARY KEY, stats TEXT NOT NULL);
CREATE TABLE witnesses(
 source TEXT NOT NULL, relation TEXT NOT NULL, target TEXT NOT NULL,
 motif TEXT NOT NULL, path TEXT NOT NULL, evidence TEXT NOT NULL, interior TEXT NOT NULL,
 PRIMARY KEY(source,relation,target,motif,path,evidence)) WITHOUT ROWID;
CREATE TABLE proposals(source TEXT NOT NULL,relation TEXT NOT NULL,target TEXT NOT NULL,
 PRIMARY KEY(source,relation,target)) WITHOUT ROWID;
CREATE TABLE rejections(part INTEGER, reason TEXT, candidate TEXT);
"""
MIN_PEERS = 3
MAX_READS = 12


def _logical(rows):
    h = sha256()
    for row in rows:
        h.update(packed(tuple(row)).encode() + b"\n")
    return h.hexdigest()


def _code():
    root = Path(__file__).parent
    files = [root.parent / "schema.py", *sorted(root.rglob("*.py"))]
    return {p.relative_to(root.parent).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in files if not p.name.startswith("test_")}


def _screen(db, c, roles):
    """Only public endpoints and declared, simple, connected witnesses."""
    if (not isinstance(c, Candidate) or type(c.path) is not tuple
            or type(c.evidence) is not tuple or not 2 <= len(c.path) <= 8
            or len(c.evidence) > 64):
        raise ValueError("Invalid motif interface")
    keys = c.path + c.evidence
    if any(not isinstance(v, str) or not v.strip() or v == "@virtual"
           for v in (c.source, c.relation, c.target, c.motif, *keys)):
        raise ValueError("Invalid candidate identifier")
    if c.source == c.target or len(set(keys)) != len(keys):
        return "repeated_identity", ()
    nodes = dict(db.execute("SELECT id,kind FROM nodes WHERE id IN (?,?)", (c.source,c.target)))
    if len(nodes) != 2:
        return "unknown_endpoint", ()
    if Role(nodes[c.source], c.relation, nodes[c.target]) not in roles:
        return "undeclared_proposal", ()
    edges = _facts(db, keys)
    if len(edges) != len(keys):
        return "unavailable_evidence", ()
    chain = [c.source]
    for k in c.path:
        a, b = edges[k]["source"], edges[k]["target"]
        if chain[-1] not in (a, b):
            return "disconnected_path", ()
        chain.append(b if a == chain[-1] else a)
    if len(set(chain)) != len(chain) or chain[-1] != c.target:
        return "non_simple_path", ()
    for k in c.evidence:
        if edges[k]["source"] not in chain and edges[k]["target"] not in chain:
            return "unrelated_evidence", ()
    if db.execute("SELECT 1 FROM observed WHERE source=? AND target=?",
                  (c.source,c.target)).fetchone():
        return "observed_dyad", ()
    return None, chain[1:-1]


def _facts(db, ids):
    keys = tuple(ids)
    if not keys:
        return {}
    placeholders = ",".join("?" for _ in keys)
    return {row["id"]: row for row in db.execute(
        f"SELECT * FROM edges WHERE id IN ({placeholders})", keys)}


def _enumerate(db, roles, parts, generate, *, verify=False):
    from . import motifs
    verify = verify or generate is motifs.enumerate_candidates
    db.executescript(DDL)
    expected = domain(db, roles, parts) if verify else None
    partitions = []
    rejects = Counter()
    for part in range(parts):
        stats = Counter()
        funnel = Counter(emitted=0, accepted=0, duplicates=0, rejected=0)
        for c in generate(db, part=part, parts=parts, stats=stats):
            funnel["emitted"] += 1
            reason, interior = _screen(db, c, roles)
            if verify:
                if reason not in (None,"observed_dyad"):
                    raise ValueError("Invalid emitted witness")
                claim(db,part,c)
            if reason:
                funnel["rejected"] += 1
                rejects[reason] += 1
                db.execute("INSERT INTO rejections VALUES(?,?,?)", (part,reason,packed(asdict(c))))
                continue
            if partition_key(interior[-1]) % parts != part:
                raise ValueError("Wrong anchor partition")
            key = (c.source, c.relation, c.target)
            row = (*key, c.motif, packed(c.path), packed(c.evidence), packed(interior))
            added = db.execute("INSERT OR IGNORE INTO witnesses VALUES(?,?,?,?,?,?,?)", row)
            if added.rowcount:
                db.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?)", key)
                funnel["accepted"] += 1
            else:
                funnel["duplicates"] += 1
        if any(type(n) is not int or n < 0 for n in stats.values()):
            raise ValueError("Invalid work counts")
        if verify:
            check_work(expected[part], stats)
        if (stats["attempts"] != stats["joins"] + stats["skipped"]
                or stats["joins"] != stats["non_simple"] + funnel["emitted"]
                or stats["emitted_paths"] != funnel["emitted"]):
            raise ValueError("Unreconciled traversal")
        if stats["skipped"]:
            stats["truncated"] = 1
        if verify and not stats["truncated"] and db.execute(
                "SELECT 1 FROM prefix_work WHERE part=? AND emitted<>expected LIMIT 1",
                (part,)).fetchone():
            raise ValueError("Incomplete anchor prefixes")
        record = dict(part=part, complete=not stats["truncated"], **funnel, work=dict(stats),
                      expected=dict(expected[part]) if verify else None)
        db.execute("INSERT INTO partitions VALUES(?,?)", (part,packed(record)))
        db.commit()
        partitions.append(record)
    if verify:
        db.execute("DROP TABLE temp.claimed_paths")
    return partitions, dict(rejects)


def _candidate(row):
    return Candidate(row["source"], row["relation"], row["target"],
                     tuple(json.loads(row["path"])), tuple(json.loads(row["evidence"])), row["motif"])


def _score_coverage(db):
    key = "source,relation,target"
    for a,b in (("proposals","scores"),("scores","proposals")):
        if db.execute(f"SELECT {key} FROM {a} EXCEPT SELECT {key} FROM {b} LIMIT 1").fetchone():
            raise ValueError("Scoring changed the proposal pool")
    if db.execute(f"SELECT 1 FROM scores GROUP BY {key} HAVING COUNT(*)<>1 LIMIT 1").fetchone():
        raise ValueError("Repeated score")


def _score_row(row):
    if not all(type(row[k]) in (float,int) and math.isfinite(row[k])
               for k in ("score","simple","hub","random")):
        raise ValueError("Nonfinite score")
    if type(row["n"]) is not int or row["n"] < 0:
        raise ValueError("Invalid matched denominator")
    if row["n"] and not all(type(row[k]) in (float,int) and math.isfinite(row[k])
                            for k in ("matched","baseline")):
        raise ValueError("Invalid matched score")
    if not row["n"] and row["matched"] is not None:
        raise ValueError("Unsupported comparison")
    if row["n"]:
        score, baseline, margin = (row[k] for k in ("score","baseline","matched"))
        if abs((score - baseline) - margin) > sum(map(math.ulp,(score,baseline,margin))):
            raise ValueError("Inconsistent control margin")
    return dict(row)


def _measure(db, c, ctrl, ev):
    """Independently account for all records cited by a paired evaluation."""
    a = ev["assessment"]
    reasons = set(ev["reasons"]) | set(a.get("missing", ())) | set(a.get("reasons", ()))
    ids = set(c.path + c.evidence)
    for field in ("peer_ids", "supporting_ids", "counterevidence_ids", "historical_ids"):
        ids.update(a.get(field, ()))
    before, after, removed = (set(a[k]) for k in ("before", "after", "removed"))
    if (before != {"check_competition"} or after != before | {"review_common_control"}
            or before != removed):
        reasons.add("no_reversible_inquiry")
    if c.motif != "common_control":
        reasons.add("structural_only")
    if not a.get("alternative") or not a.get("discriminators"):
        reasons.add("missing_alternative_test")
    reached = {}
    for stage in ("before", "after", "removed"):
        state = a.get("reachability", {}).get(stage, {})
        paths = {tuple(p) for p in state.get("paths", ())}
        if state.get("count", 0) != len(paths) or len(paths) != len(state.get("paths", ())):
            reasons.add("inconsistent_reach")
        for path in paths:
            if len(path) < 2 or len(set(path)) != len(path) or path.count("@virtual") > (1 if stage == "after" else 0):
                reasons.add("invalid_path")
            ids.update(k for k in path if k != "@virtual")
        reached[stage] = paths
    added = reached["after"] - reached["before"]
    trace = a.get("reachability", {})
    restored = (before == removed and set(trace) == {"before","after","removed"} and trace.get("before") == trace.get("removed"))
    if (not restored or not reached["before"] < reached["after"]
            or any(p.count("@virtual") != 1 for p in added)):
        reasons.add("no_reversible_reach")
    if any(type(ev[k]) not in (int,float) or ev[k] != 1 for k in ("change","quality")):
        reasons.add("unsupported_inference")
    if ctrl["n"] < MIN_PEERS:
        reasons.add("insufficient_peers")
    elif ctrl["matched"] <= 0:
        reasons.add("no_margin")
    rows = _facts(db, ids)
    historical = set(a.get("historical_ids", ()))
    if historical:
        reasons.add("historical_counterevidence")
        for key in historical:
            row = db.execute("SELECT * FROM inactive_edges WHERE id=?", (key,)).fetchone()
            if not row or key in rows:
                raise ValueError("Invalid historical reference")
            rows[key] = row
    if len(rows) != len(ids):
        raise ValueError("Unresolved evidence")
    reads = {k:set(json.loads(row["reads"])) for k,row in rows.items()}
    if added:
        reasons.update(premise_errors(c,rows,added,reads))
    units = set().union(*reads.values())
    if len(units) > MAX_READS:
        reasons.add("read_budget")
    # No credit for parallel assertions, supporting citations or peer count.
    docs = {rows[k]["sha256"] for k in c.path}
    depth = len({(rows[k]["source"], rows[k]["relation"], rows[k]["target"]) for k in c.path})
    if len(docs) < 2 or len(units) < 2:
        reasons.add("single_source")
    return dict(reasons=sorted(reasons), reads=len(units), documents=len(docs),
                depth=depth, increment=len(after - before), restored=restored,
                added_paths=len(added))


def _decide(db, evaluate):
    db.execute("""CREATE TABLE decisions(
        source TEXT, relation TEXT, target TEXT, motif TEXT, path TEXT, evidence TEXT,
        eligible INTEGER, documents INTEGER, depth INTEGER, reads INTEGER, margin REAL,
        metrics TEXT, evaluation TEXT,
        PRIMARY KEY(source,relation,target,motif,path,evidence)) WITHOUT ROWID""")
    stats, veto = Counter(), Counter()
    rows = db.execute("""SELECT w.*,s.* FROM witnesses w JOIN scores s
        USING(source,relation,target) ORDER BY w.source,w.relation,w.target,w.motif,w.path,w.evidence""")
    for row in rows:
        c = _candidate(row)
        ctrl = _score_row(row)
        ev = evaluate(db,c)
        metrics = _measure(db,c,ctrl,ev)
        reasons = metrics["reasons"]
        veto.update(reasons)
        stats["assessed"] += 1
        stats["vetoed"] += bool(reasons)
        stats["restored"] += metrics["restored"]
        stats["incremented"] += metrics["increment"] > 0
        stats["over_budget"] += metrics["reads"] > MAX_READS
        stats["truncated"] += bool(ev.get("truncated") or ev["assessment"].get("truncated"))
        db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (c.source,c.relation,c.target,c.motif,row["path"],row["evidence"],
                    int(not reasons),metrics["documents"],metrics["depth"],metrics["reads"],
                    ctrl["matched"],packed(metrics),packed(ev)))
    db.commit()
    return dict(stats), dict(veto)


def _rank(db, top, explain):
    # One best independently qualifying witness per proposed directed triple.
    # Multiple disclosures of one relationship cannot lift its rank.
    terms = "documents DESC,json_extract(metrics,'$.increment') DESC,depth DESC,reads,margin DESC"
    ids = "source,relation,target,motif,path,evidence"
    db.execute(f"""CREATE TABLE qualified AS SELECT * FROM (
        SELECT *,row_number() OVER (PARTITION BY source,relation,target ORDER BY
            eligible DESC,json_array_length(metrics,'$.reasons'),{terms},motif,path,evidence) AS position
        FROM decisions) WHERE position=1""")
    total = db.execute("SELECT count(*) FROM qualified WHERE eligible=1").fetchone()[0]

    # Keep the strongest path per event, even when a triple has other witnesses.
    # Unknown rounds of the same lot are grouped for review, never merged as facts.
    db.execute(f"""CREATE TABLE event_review AS WITH events AS (
        SELECT d.*,json_array(
            coalesce(json_extract(e.locator,'$.ocid'), e.target),
            json_extract(e.locator,'$.lot'),json_extract(e.locator,'$.round')) event_key
        FROM decisions d JOIN edges e ON e.id=json_extract(d.path,'$[#-1]')
        WHERE d.motif='common_control' AND json_valid(e.locator))
        SELECT * FROM (SELECT *, count(*) OVER (PARTITION BY event_key) alternatives,
            row_number() OVER (PARTITION BY event_key ORDER BY eligible DESC,
              json_array_length(metrics,'$.reasons'),{terms},{ids}) position FROM events)
        WHERE position=1""")

    def shortlist(eligible):
        items = []
        selector = "event_review" if eligible is None else "qualified WHERE eligible=?"
        params = (top,) if eligible is None else (eligible,top)
        for row in db.execute(f"""SELECT * FROM {selector} ORDER BY eligible DESC,
            json_array_length(metrics,'$.reasons'),{terms},{ids} LIMIT ?""",params):
            c = _candidate(row)
            ctrl = dict(db.execute("SELECT * FROM scores WHERE source=? AND relation=? AND target=?",
                                   (c.source,c.relation,c.target)).fetchone())
            ev = json.loads(row["evaluation"])
            metrics = json.loads(row["metrics"])
            ev["pipeline_reasons"] = metrics["reasons"]
            record = explain(db,c,controls=ctrl,evaluation=ev,metrics=metrics)
            if record["budget"]["distinct"] != metrics["reads"] or bool(record["reasons"]) == bool(row["eligible"]):
                raise ValueError("Explanation contradicts decision")
            items.append(dict(candidate=asdict(c), controls=ctrl, metrics=metrics, explanation=record))
            if eligible is None:
                items[-1].update(event=json.loads(row["event_key"]),witnesses=row["alternatives"])
        return items

    return total, shortlist(1), shortlist(0), shortlist(None)


def _funnel(db):
    """Population denominators. Candidate sets include diagnostic roles."""
    result = {}
    for stage, query in (
        ("proposals", "SELECT source,target FROM proposals"),
        ("supported", "SELECT source,target FROM scores WHERE n>=3"),
        ("positive_margin", "SELECT source,target FROM scores WHERE n>=3 AND matched>0"),
        ("eligible", "SELECT source,target FROM qualified WHERE eligible=1"),
    ):
        terms = result[stage] = {}
        for key in ("source","target"):
            n, entities, top, sum5, sq = db.execute(f"""
                SELECT sum(n),count(*),max(n),sum(n) FILTER (WHERE i<=5),sum(1.0*n*n)
                FROM (SELECT count(*) n,row_number() OVER (ORDER BY count(*) DESC,{key}) i
                      FROM ({query}) GROUP BY {key})""").fetchone()
            terms[key] = dict(total=n or 0,distinct=entities,top_share=top/n if n else None,
                              top5_share=sum5/n if n else None,hhi=sq/n**2 if n else None)
    return result


def _coverage(db):
    def pairs(query):
        return {str(k): n for k,n in db.execute(query)}
    data = dict(connected=pairs("SELECT kind,count(*) FROM nodes WHERE degree>0 GROUP BY kind"),
                roles=pairs("SELECT relation,count(*) FROM edges GROUP BY relation"),
                families=pairs("SELECT family,count(*) FROM edges GROUP BY family"),
                degree=pairs("SELECT degree,count(*) FROM nodes GROUP BY degree"),
                motifs=pairs("SELECT motif,count(*) FROM witnesses GROUP BY motif"))
    data["reads"] = db.execute("SELECT count(DISTINCT j.value) FROM edges e,json_each(e.reads) j").fetchone()[0]
    data["pins"] = db.execute("SELECT count(DISTINCT sha256) FROM edges").fetchone()[0]
    row = db.execute("""WITH companies(id) AS (
        SELECT source FROM edges WHERE relation IN ('bid_for','supplier_of')
        UNION SELECT target FROM edges WHERE relation='contracted_with')
        SELECT count(*), count(*) FILTER (WHERE EXISTS
        (SELECT 1 FROM edges e WHERE e.target=c.id AND e.relation='controls')),
        count(*) FILTER (WHERE EXISTS
        (SELECT 1 FROM edges e WHERE e.source=c.id AND e.relation='controls'))
        FROM companies c JOIN nodes n ON n.id=c.id WHERE n.kind='company'""").fetchone()
    data.update(procurement_companies=row[0], controlled_procurement_companies=row[1],
                controlling_procurement_companies=row[2])
    crossing = db.execute("""WITH procurement(id) AS (
        SELECT source FROM edges WHERE relation IN ('bid_for','supplier_of')
        UNION SELECT target FROM edges WHERE relation='contracted_with'),
        crossing AS (SELECT DISTINCT source,target FROM edges
            WHERE relation='controls' AND target IN procurement)
        SELECT count(*),count(DISTINCT source),count(DISTINCT target),
        (SELECT count(*) FROM (SELECT source FROM crossing UNION SELECT target FROM crossing))
        FROM crossing""").fetchone()
    data.update(crossing_pairs=crossing[0], crossing_parents=crossing[1],
                crossing_children=crossing[2], crossing_companies=crossing[3])
    return data


def _summary(db):
    result = {}
    for name in ("simple","hub","score","matched","random","n"):
        row = db.execute(f"SELECT count({name}),min({name}),max({name}),avg({name}) FROM scores").fetchone()
        result[name] = dict(zip(("count","min","max","mean"),row))
    result["minimum_met"] = db.execute("SELECT count(*) FROM scores WHERE n>=?",(MIN_PEERS,)).fetchone()[0]
    return result


def discover(source: Source, db: sqlite3.Connection, *, parts=8, top=20):
    """Consume streams once. A failed database is evidence only, never resumed."""
    from . import controls, evaluation, explanation, motifs, store

    if type(parts) is not int or not 1 <= parts <= 4096 or type(top) is not int or not 1 <= top <= 20:
        raise ValueError("Invalid discovery limits")
    if db.in_transaction or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        raise ValueError("Need a fresh database")
    db.execute("PRAGMA temp_store=FILE")
    db.execute("PRAGMA cache_size=-32768")
    times = {}
    started = time.monotonic()
    code = _code()
    inventory = store.build(db, source)
    times["ingest"] = time.monotonic() - started
    start = time.monotonic()
    partitions, rejected = _enumerate(db, set(source.roles), parts, motifs.enumerate_candidates, verify=True)
    times["enumeration"] = time.monotonic() - start
    counts = {table:db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("nodes","edges","proposals","witnesses","rejections","partitions")}
    counts["alternate_witnesses"] = counts["witnesses"] - counts["proposals"]
    if counts["partitions"] != parts or counts["witnesses"] != sum(p["accepted"] for p in partitions):
        raise ValueError("Incomplete partition inventory")
    truncated = any(p["work"].get("skipped") or p["work"].get("truncated") for p in partitions)
    metrics, veto, comparisons, scoring = {}, {}, {}, {}
    eligible, ranked, rejected_examples, events = 0, [], [], []
    if not truncated:
        start = time.monotonic()
        scoring = controls.score(db,seed=0,expected=(counts["proposals"],counts["witnesses"]))
        times["score"] = time.monotonic() - start
        truncated = bool(scoring.get("truncated"))
    if not truncated:
        _score_coverage(db)
        comparisons = _summary(db)
        start = time.monotonic()
        metrics, veto = _decide(db,evaluation.evaluate)
        if metrics.get("assessed",0) != counts["witnesses"]:
            raise ValueError("Incomplete assessment")
        truncated = bool(metrics.get("truncated"))
        if not truncated:
            eligible, ranked, rejected_examples, events = _rank(db,top,explanation.explain)
        times["assessment"] = time.monotonic() - start
    db.commit()
    counts.update(eligible=None if truncated else eligible, returned=len(ranked))
    if code != _code():
        raise ValueError("Code changed during discovery")
    counts["bid_events_reviewed"] = None if truncated else db.execute(
        "SELECT count(*) FROM event_review").fetchone()[0]
    replay = {"code":code,"parts":parts,"top":top,"seed":0,
              "minimum_peers":MIN_PEERS,"maximum_reads":MAX_READS}
    for table, order in (("roles","source_kind,relation,target_kind"),
                         ("inactive_edges","id"),("proposals","source,relation,target"),
                         ("prefix_work","part,motif,anchor,controller,prefix"),("partitions","part"),("nodes","id"),("edges","id"),("observed","source,target"),
                         ("witnesses","source,relation,target,motif,path,evidence"),
                         ("scores","source,relation,target"),
                         ("decisions","source,relation,target,motif,path,evidence")):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone():
            replay[table] = _logical(db.execute(f"SELECT * FROM {table} ORDER BY {order}"))
    replay["rejections"] = _logical(db.execute("SELECT reason,candidate FROM rejections ORDER BY 1,2"))
    coverage = _coverage(db)
    funnel = {} if truncated else _funnel(db)
    if "facts" in source.metadata and source.metadata["facts"] != coverage["roles"]:
        raise ValueError("Manifest fact inventory differs from store")
    times["total"] = time.monotonic()-started
    return dict(scope="Private research only. No selection or conduct finding.",
                cutoff=source.cutoff, metadata=source.metadata, inventory=inventory,
                funnel=funnel, output_limited=None if truncated else eligible>top,
                counts=counts, partitions=partitions, rejected=rejected, truncated=truncated,
                scoring=scoring, comparisons=comparisons, contrasts=metrics, vetoes=veto,
                event_review=events, ranked=ranked, near_misses=rejected_examples, coverage=coverage, replay=replay, seconds=times)
