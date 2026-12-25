"""Cross-check admitted public projections without using production adapters."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import json
import re
import sqlite3

from .evidence import require
from .pages import pages
from .registry import _file, _projected, _unique


def _strict(root, name, item):
    """Reconcile the separately retained ASCII-normalization audit."""
    if "strict" not in item:
        return set()
    detail = json.loads(_file(root/(name+".audit")).read_bytes(), object_pairs_hook=_unique)
    require(detail == item["strict"] and all(detail[k] == item[k] for k in
            ("raw_sha256","sha256")), "strict audit pin")
    ids = detail["excluded"]
    require(all(type(x) is int and x > 0 for x in ids) and len(ids) == len(set(ids)),
            "strict exclusion domain")
    counts = item["counts"]
    require(sum(detail["dispositions"].values()) == sum(counts.values()) and
            detail["counts"]["ascii"]+len(ids) == sum(counts.get(k,0) for k in
            ("controls","registered_psc","reported_share_interest")), "strict totals")
    return set(ids)


def _instant(value):
    """Compare normalized UTC projections without rounding fractional seconds."""
    from datetime import datetime
    from decimal import Decimal
    require(isinstance(value,str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?Z",
        value), "expected UTC timestamp")
    return datetime.fromisoformat(value[:19]), Decimal("0"+value[19:-1])


def _current(row, cutoff):
    _instant(row["published"])
    return (row["status"] in ("active","valid") and row["published"][:10] <= cutoff and
            (row.get("date") is None or _instant(row["date"]) <= _instant(row["published"])))


def _expected(root, manifest, dates, parts):
    cutoff = manifest["cutoff"]
    if parts == 33:
        require(all("strict" in p for p in manifest["psc"][:31]), "missing strict audit")
        calendar = [f"2026-11-{i:02}" for i in range(1,31)]
        require(list(dates) == manifest["summary"]["fts_days"] == calendar and
                manifest["summary"]["pagination_verified"] is True and
                manifest["summary"]["provisional"] is False and cutoff == "2026-12-25",
                "final G2 inventory domain")
    keys = registrations(root,manifest) if "crosswalk" in manifest else None

    def admitted(when, *companies):
        return keys is None or all(k in keys and keys[k] <= when for k in companies)

    require(len(manifest["psc"]) == parts and 1 <= parts <= 33, "PSC domain")
    for i, item in enumerate(manifest["psc"], 1):
        name = f"psc-snapshot-{cutoff}_{i}of33"
        raw = _file(root/(name+".json")).read_bytes()
        require(json.loads(raw, object_pairs_hook=_unique) ==
                {k:v for k,v in item.items() if k != "strict"}, "PSC manifest")
        omitted = _strict(root,name,item)
        path = root/(name+".jsonl")
        digest, counts = _projected(path, cutoff, sum(item["counts"].values()))
        require(digest == item["sha256"] and all(counts[k] == item["counts"].get(k,0) for k in
                ("controls","registered_psc","reported_share_interest")), "PSC inventory")
        with path.open("rb") as f:
            for line in f:
                ordinal, a, relation, b, notice, rights = json.loads(line)
                if ordinal in omitted:
                    omitted.remove(ordinal)
                    continue
                if not admitted(notice,a,b):
                    continue
                locator = dict(member=name+".txt",line=ordinal,notified_on=notice,rights=rights,
                               direct=None,observed=cutoff,basis="corporate PSC snapshot")
                yield (f"{name}.txt:{ordinal}", a, relation, b, cutoff, "PSC:"+cutoff+":"+b,
                       item["raw_sha256"], "CompaniesHouse", json.dumps(locator))
        require(not omitted, "unknown excluded line")
    pins = {p["file"]: p["sha256"] for p in manifest["fts"]}
    require(len(pins) == len(manifest["fts"]), "repeated page")
    pages(root/"fts", dates, pins=pins)
    releases = {}
    seen = {}
    for item in manifest["fts"]:
        path = root/"fts"/item["file"]
        page = json.loads(path.read_bytes())
        require(page["sha256"] == item["raw_sha256"] and page["url"] == item["url"], "page pin")
        if "guards" in item or "release_guards" in page:
            require(len(page["release_guards"]) == item["guards"] <= page["counts"]["releases"],
                    "guard coverage")
            require({r["release"] for r in page["rows"]} <=
                    {g[0] for g in page["release_guards"]}, "unguarded retained release")
            for rid,digest in page["release_guards"]:
                require(rid and re.fullmatch("[a-f0-9]{64}",digest) and
                        releases.setdefault(rid,digest) == digest, "release conflict")
        for row in page["rows"]:
            key = row["release"],row["kind"],row["id"]
            signature = {k:v for k,v in row.items()
                         if k not in ("identifier","pointer","contracts","lot_pointer","buyer_pointer")}
            signature["contracts"] = sorted(json.dumps({k:v for k,v in c.items() if k!="pointer"},
                                              sort_keys=True) for c in row.get("contracts",()))
            if key in seen:
                require(seen[key] == signature, "conflicting procurement versions")
                continue
            seen[key] = signature
            released = row["published"][:10]
            if not _current(row,cutoff):
                continue
            firm, buyer = row["company"], row["buyer"]
            if not admitted(min(released,(row["date"] or released)[:10]),firm):
                continue
            lot = "FTS:"+":".join(row[k] for k in ("ocid","release","lot"))
            unit = "FTS:"+row["release"]
            locator = {k:v for k,v in row.items() if k != "contracts"}
            locator["observed"] = cutoff
            suffix = (released, unit, page["sha256"], "FTS")
            if row["kind"] == "bid":
                locator.update(sole=True, competitive=None, round=None, bid_id=row["id"],
                               submitted=row["date"][:10] if row["date"] else None)
            yield (unit+":"+row["kind"]+":"+row["id"], firm,
                   "bid_for" if row["kind"]=="bid" else "supplier_of",lot,
                   *suffix,json.dumps(locator,sort_keys=True))
            if buyer:
                yield lot+":buyer",buyer,"procures",lot,*suffix,json.dumps(locator,sort_keys=True)
                for c in row.get("contracts", ()):
                    if c["signed"] and _instant(c["signed"]) <= _instant(row["published"]) and admitted(c["signed"][:10],firm):
                        yield (unit+":contract:"+c["id"],buyer,"contracted_with",firm,*suffix,
                               json.dumps(dict(locator,contract=c),sort_keys=True))


def crosscheck(db, path, pin, dates, parts, *, projection_only=False):
    """On-disk exact set comparison. The raw archive is outside this proof."""
    content = _file(path).read_bytes()
    require(sha256(content).hexdigest() == pin, "input manifest pin")
    manifest = json.loads(content, object_pairs_hook=_unique)
    cutoff = manifest["cutoff"]
    require("crosswalk" in manifest or projection_only is True, "registration binding required")
    require(not db.execute("SELECT 1 FROM inactive_edges LIMIT 1").fetchone(), "unexpected history")
    if not projection_only:
        require(not db.execute("""SELECT * FROM observed EXCEPT SELECT source,target FROM edges
            EXCEPT SELECT target,source FROM edges LIMIT 1""").fetchone(), "extra observed dyad")
    require(cutoff == db.execute("SELECT value FROM meta WHERE key='cutoff'").fetchone()[0], "cutoff")
    with closing(sqlite3.connect("")) as expected:
        expected.executescript("""PRAGMA cache_size=-16384;
            CREATE TABLE facts(id TEXT PRIMARY KEY, a,r,b,published,unit,pin,family,loc)
            WITHOUT ROWID;""")
        for row in _expected(path.parent, manifest, dates, parts):
            if expected.execute("INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?,?,?,?)",row).rowcount:
                continue
            old = expected.execute("SELECT * FROM facts WHERE id=?", (row[0],)).fetchone()
            require(old == row or (row[2] == "procures" and old[:-1] == row[:-1]), "conflicting fact")
        q = """SELECT id,source,relation,target,published,reads,sha256,family,locator,start,end
               FROM edges ORDER BY id"""
        counts = Counter()
        for ref, obs in zip_longest(expected.execute("SELECT * FROM facts ORDER BY id"),db.execute(q)):
            require(ref and obs and tuple(obs[:5]) == ref[:5] and json.loads(obs[5]) == [ref[5]]
                    and tuple(obs[6:8]) == ref[6:8] and obs[9] == obs[10] == cutoff,
                    "projection identity")
            got = json.loads(obs[8], object_pairs_hook=_unique)
            want = json.loads(ref[8])
            require(want.keys() == got.keys() and all(type(got[k]) is type(v) and got[k] == v
                    for k,v in want.items()), "locator discrepancy")
            if ref[7] == "CompaniesHouse":
                require(got.get("direct") is None and got.get("votes_min") is None, "imputed rights")
            elif ref[2] == "bid_for":
                require(got.get("available_votes_min") is None, "imputed capacity")
            counts[ref[2]] += 1
        return dict(counts)


def registrations(root, manifest):
    """Derive the entire requested identity crosswalk from seven CSV projections."""
    import csv
    from datetime import date
    cross = manifest["crosswalk"]
    snapshot = manifest["cutoff"]
    domain = set()
    for i,part in enumerate(manifest["psc"],1):
        name = part["file"]
        require(name == f"psc-snapshot-{snapshot}_{i}of33.jsonl" and
                sha256(_file(root/name).read_bytes()).hexdigest() == part["sha256"], "PSC binding")
        excluded = _strict(root,name[:-6],part)
        with (root/name).open("rb") as f:
            for raw in f:
                row = json.loads(raw)
                if row[0] not in excluded:
                    domain.update((row[1],row[3]))
    for part in manifest["fts"]:
        name = part["file"]
        require(name == Path(name).name and sha256(
            _file(root/"fts"/name).read_bytes()).hexdigest() == part["sha256"], "page binding")
        domain.update(r["company"] for r in json.loads(
            (root/"fts"/name).read_bytes())["rows"]
            if _current(r,snapshot))
    require(len(cross["register"]["parts"]) == 7, "register domain")
    matched = {}
    for i, meta in enumerate(cross["register"]["parts"],1):
        name = f"BasicCompanyData-{snapshot}-part{i}_7"
        require(meta["file"] == name+".csv" and json.loads(
            _file(root/(name+".json")).read_bytes(),object_pairs_hook=_unique) == meta, "register metadata")
        path = _file(root/meta["file"])
        from hashlib import file_digest
        with path.open("rb") as data:
            require(file_digest(data,"sha256").hexdigest() == meta["sha256"], "register digest")
        with path.open(encoding="utf-8", newline="") as data:
            for num,status,category,_,inc,ordinal in csv.reader(data,strict=True):
                k = "GB-COH:"+num
                if k in domain:
                    matched[k] = None if k in matched else (inc,status,category,i,int(ordinal))
    reasons = Counter()
    valid = {}
    for k in domain:
        if k not in matched:
            reasons["missing_key"] += 1
        elif matched[k] is None:
            reasons["ambiguous_key"] += 1
        else:
            inc,status,category,i,line = matched[k]
            try:
                d = date.fromisoformat("-".join(inc.split("/")[::-1])).isoformat()
            except ValueError:
                reasons["unknown_incorporation"] += 1
                continue
            if category in ("","Limited Partnership","Scottish Partnership"):
                reasons["unsupported_form"] += 1
                continue
            reasons["active" if status == "Active" else "other_status"] += 1
            valid[k] = (d,status,category,i,line)
    require(dict(reasons) == cross["coverage"], "registration exclusions")
    name = cross["file"]
    require(name == Path(name).name and _file(root/name), "crosswalk name")
    h = sha256()
    with (root/name).open("rb") as data:
        for k, line in zip_longest(sorted(valid),data):
            require(k and line and json.loads(line) == [k,*valid[k]], "registration mismatch")
            h.update(line)
    require(h.hexdigest() == cross["sha256"], "crosswalk pin")
    return {k:v[0] for k,v in valid.items()}
