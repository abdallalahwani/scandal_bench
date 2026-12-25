"""Corporate projection audit only. No HTTP access or bulk personal records."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from .evidence import day, require


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate key")
    return result


def _file(path):
    require(path.is_file() and not path.is_symlink(), "missing or linked input")
    return path


def _projected(path, cutoff, total):
    counts = Counter()
    digest = sha256()
    previous = 0
    with _file(path).open("rb") as rows:
        for row in rows:
            digest.update(row)
            i, parent, role, child, notice, rights = json.loads(row)
            require(type(i) is int and previous < i <= total, "locator order")
            previous = i
            require(parent != child and all(re.fullmatch(
                r"GB-COH:(?!00000000$)(?:[0-9]{8}|(?:SC|NI|OC|SO|NC)[0-9]{6})", value)
                for value in (parent, child)), "registered identity")
            require(day(notice) < cutoff, "notification cutoff")
            require(rights == sorted(set(rights)) and all(re.fullmatch(
                r"(?:ownership-of-shares-25-to-50|(?:ownership-of-shares|voting-rights)"
                r"-(?:50-to-75|75-to-100))-percent", v) for v in rights), "right")
            derived = ("controls" if any(r.startswith("voting-rights-") for r in rights)
                       else "reported_share_interest" if rights else "registered_psc")
            require(derived == role, "misclassified right")
            counts[derived] += 1
    return digest.hexdigest(), counts


def registry(root, cutoff, parts, catalogue_pin, *, manifest_pins=None):
    """Bind projected rows to the externally declared list and optional manifest pins.

    When manifest_pins is absent, return the measured pins for later comparison.
    Unretained raw archive contents and excluded rows remain producer assertions.
    """
    root = Path(root)
    require(type(parts) is int and 0 < parts <= 4096, "domain")
    catalogue = _file(root/"psc-list.html").read_bytes()
    require(sha256(catalogue).hexdigest() == catalogue_pin, "catalogue pin")
    prefix = "psc-snapshot-" + day(cutoff) + "_"
    names = [f"{prefix}{i}of{parts}" for i in range(1, parts+1)]
    listed = re.findall(r'href="(' + re.escape(prefix) + r'[^"/]+)\.zip"', catalogue.decode())
    require(sorted(listed) == sorted(names), "catalogue coverage")
    for ext in (".json", ".jsonl"):
        require({p.stem for p in root.glob(prefix + "*" + ext)} == set(names), "part coverage")
    pins, raw, totals = {}, set(), Counter()
    for name in names:
        contents = _file(root/(name+".json")).read_bytes()
        pins[name] = sha256(contents).hexdigest()
        item = json.loads(contents, object_pairs_hook=_unique)
        require(item["url"] == "https://download.companieshouse.gov.uk/" + name + ".zip"
                and item["file"] == name+".jsonl" and item["observed"] == cutoff, "version")
        require(re.fullmatch("[0-9a-f]{64}", item["raw_sha256"]) and item["raw_sha256"] not in raw,
                "raw duplicate or invalid digest")
        raw.add(item["raw_sha256"])
        c = item["counts"]
        require(all(type(v) is int and v >= 0 for v in c.values()) and
                0 < sum(c.values()) <= 1000000, "input counts")
        require(set(c) <= {"controls", "reported_share_interest", "registered_psc",
                          "other", "ceased", "unresolved_registry", "identifier", "date"},
                "unrecognized partition category")
        pin, counts = _projected(root/item["file"], cutoff, sum(c.values()))
        require(pin == item["sha256"], "projection pin")
        for role in ("controls", "reported_share_interest", "registered_psc"):
            require(c.get(role, 0) == counts[role], "projected counts")
        totals.update(c)
    require(manifest_pins is None or pins == manifest_pins, "manifest inventory")
    return dict(parts=len(raw), manifest_pins=pins, counts=dict(totals),
                externally_pinned=manifest_pins is not None)


def registered(root, cutoff, manifest_pins, *, graph_ids=(), require_match=False):
    """Distinct company numbers across the whole monthly projection, on disk.

    graph_ids is a stream of canonical GB-COH strings, not a graph mutation.
    """
    import csv
    from contextlib import closing
    import sqlite3
    from hashlib import file_digest

    root = Path(root)
    prefix = "BasicCompanyData-" + day(cutoff) + "-part"
    parts = {prefix + str(i) + "_7" for i in range(1, 8)}
    require(set(manifest_pins) == parts, "company manifests")
    for ext in (".csv", ".json"):
        require({p.stem for p in root.glob(prefix+"*"+ext)} == parts, "company parts")
    total = rejected = 0
    raw = set()
    with closing(sqlite3.connect("")) as db:
        db.executescript("""
            PRAGMA temp_store=FILE;
            PRAGMA cache_size=-32768;
            CREATE TABLE companies(id TEXT PRIMARY KEY, status TEXT, category TEXT, country TEXT,
                                   inc TEXT, conflict INT DEFAULT 0,copies INT DEFAULT 1) WITHOUT ROWID;
            CREATE TABLE connected(id TEXT PRIMARY KEY) WITHOUT ROWID;
        """)
        for name in sorted(parts):
            meta = _file(root/(name+".json")).read_bytes()
            require(sha256(meta).hexdigest() == manifest_pins[name], "company manifest")
            m = json.loads(meta, object_pairs_hook=_unique)
            require(m["url"] == "https://download.companieshouse.gov.uk/"+name+".zip"
                    and m["file"] == name+".csv" and re.fullmatch("[a-f0-9]{64}", m["raw_sha256"])
                    and m["raw_sha256"] not in raw, "company archive")
            raw.add(m["raw_sha256"])
            path = _file(root/m["file"])
            with path.open("rb") as stream:
                require(file_digest(stream, "sha256").hexdigest() == m["sha256"], "company projection")
            c = m["counts"]
            require(type(c["rows"]) is int and c["rows"] > 0 and
                    type(c["rejected"]) is int and c["rejected"] >= 0, "company counts")

            def rows():
                last = 1
                count = 0
                with path.open(newline="", encoding="utf-8") as data:
                    for key, status, category, country, inc, line in csv.reader(data, strict=True):
                        require(re.fullmatch("[A-Z0-9]{8}", key) and
                                last < int(line) <= c["rows"] + c["rejected"] + 1, "company row")
                        last = int(line)
                        count += 1
                        yield key, status, category, country, inc
                require(count == c["rows"], "company row count")

            db.executemany("""INSERT INTO companies(id,status,category,country,inc)
                VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET copies=copies+1,
                conflict=conflict OR (status,category,country,inc)<>
                (excluded.status,excluded.category,excluded.country,excluded.inc)""", rows())
            # Use the keyed inventory itself for multiplicity, not SQLite rowcount.
            total += c["rows"]
            rejected += c["rejected"]
            db.commit()
        for k in graph_ids:
            require(re.fullmatch("GB-COH:[A-Z0-9]{8}", k), "company key")
            db.execute("INSERT OR IGNORE INTO connected VALUES(?)", (k[7:],))
        n, conflicts, active, repeated, copies = db.execute("""
            SELECT count(*),sum(conflict),sum(status='Active' AND copies=1),
                   sum(copies>1),sum(copies) FROM companies""").fetchone()
        require(copies == total, "register multiplicity")
        connected, matched, ambiguous = db.execute("""
            SELECT count(*),coalesce(sum(c.copies=1),0),coalesce(sum(c.copies>1),0)
            FROM connected g LEFT JOIN companies c ON g.id=c.id""").fetchone()
    if require_match:
        require(connected and matched == connected, "unresolved company registration")
    return dict(distinct=n, projected=total, duplicates=total-n, conflicts=conflicts,
                active_unique=active, other_unique=n-repeated-active, duplicate_keys=repeated,
                rejected=rejected, graph_keys=connected, matched=matched, ambiguous=ambiguous,
                missing=connected-matched-ambiguous, all_matched=bool(connected and connected==matched))
