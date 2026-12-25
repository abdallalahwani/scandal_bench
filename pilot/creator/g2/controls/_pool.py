"""Private disk-backed grouping. Upstream supplies the frozen opportunity stream."""
from itertools import groupby
from operator import itemgetter
from hashlib import sha256

from ._numeric import contrast, decode, encode, wire

METHODS = ("simple", "hub", "random", "graph", "matched")


def initialize(db):
    db.executescript("""
        PRAGMA temp_store=FILE;
        PRAGMA cache_size=-16384;
        PRAGMA temp.cache_size=-8192;
        CREATE TABLE pool(
          id INTEGER PRIMARY KEY, a TEXT, r TEXT, b TEXT,
          stratum TEXT, dyad TEXT, simple INTEGER, hub INTEGER, random INTEGER,
          paths INTEGER, mass TEXT, graph REAL, n INTEGER, baseline REAL, matched REAL,
          UNIQUE(a,r,b));
        CREATE TABLE path(
          id INTEGER, middle TEXT, weight TEXT,
          PRIMARY KEY(id,middle)) WITHOUT ROWID;
        CREATE TABLE means(
          stratum TEXT, dyad TEXT, twice TEXT,
          PRIMARY KEY(stratum,dyad)) WITHOUT ROWID;
        CREATE TABLE totals(
          stratum TEXT PRIMARY KEY, pairs INTEGER, twice TEXT) WITHOUT ROWID;
        CREATE TABLE spans(
          method TEXT, value NUMERIC, first INTEGER, last INTEGER,
          PRIMARY KEY(method,value)) WITHOUT ROWID;
    """)


def _mass(db):
    rows = db.execute("""SELECT p.id,w.weight FROM pool p
                         LEFT JOIN path w USING(id) ORDER BY p.id""")
    for i, group in groupby(rows, itemgetter(0)):
        count = total = 0
        for _, weight in group:
            if weight is not None:
                count += 1
                total += decode(weight)
        yield count, encode(total), float(total), i


def _means(db):
    rows = db.execute("SELECT stratum,dyad,mass FROM pool ORDER BY stratum,dyad")
    for (s, d), group in groupby(rows, itemgetter(0, 1)):
        values = [decode(row[2]) for row in group]
        if len(values) not in (1, 2):
            raise ValueError("duplicate peer orientation")
        yield s, d, encode(sum(values) * (2 // len(values)))


def _totals(db):
    rows = db.execute("SELECT stratum,twice FROM means ORDER BY stratum")
    for s, group in groupby(rows, itemgetter(0)):
        total = count = 0
        for _, twice in group:
            total += decode(twice)
            count += 1
        yield s, count, encode(total)


def _contrasts(db):
    for i, mass, count, total, own in db.execute("""
            SELECT p.id,p.mass,t.pairs,t.twice,m.twice FROM pool p
            JOIN means m USING(stratum,dyad) JOIN totals t USING(stratum)"""):
        n = count - 1
        mean, delta = contrast(decode(mass), decode(total) - decode(own), n)
        yield n, mean, delta, i


def _spans(db, method):
    first = 1
    for value, count in db.execute(f"""SELECT {method},count(*) FROM pool
            WHERE {method} IS NOT NULL GROUP BY {method} ORDER BY {method} DESC"""):
        yield method, value, first, first + count - 1
        first += count


def finalize(db):
    # Do not mutate a table while a grouping cursor still reads it.
    db.execute("CREATE TABLE stage(x,y,z,id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO stage VALUES(?,?,?,?)", _mass(db))
    db.execute("""UPDATE pool SET paths=x,mass=y,graph=z
                  FROM stage WHERE pool.id=stage.id""")
    db.execute("DELETE FROM stage")
    db.execute("CREATE INDEX by_pair ON pool(stratum,dyad)")
    db.executemany("INSERT INTO means VALUES(?,?,?)", _means(db))
    db.executemany("INSERT INTO totals VALUES(?,?,?)", _totals(db))
    db.executemany("INSERT INTO stage VALUES(?,?,?,?)", _contrasts(db))
    db.execute("""UPDATE pool SET n=x,baseline=y,matched=z
                  FROM stage WHERE pool.id=stage.id""")
    for method in METHODS:
        db.executemany("INSERT INTO spans VALUES(?,?,?,?)", _spans(db, method))
    digest = sha256()
    for key in db.execute("SELECT a,r,b FROM pool ORDER BY a,r,b"):
        digest.update(wire(tuple(key)).encode("ascii") + b"\n")
    count, paths, zero, missing, incomplete = db.execute("""
        SELECT count(*),coalesce(sum(paths),0),count(*) FILTER(WHERE paths=0),
          count(*) FILTER(WHERE n=0),count(*) FILTER(WHERE n IS NULL OR graph IS NULL)
        FROM pool""").fetchone()
    if incomplete:
        raise ValueError("incomplete controls")
    return dict(pool_sha256=digest.hexdigest(), opportunities=count, distinct_paths=paths,
                zero_paths=zero, unmatched=missing, matched_population=count-missing)


def read(db, key=None):
    limits = ",".join(f"s{i}.first,s{i}.last" for i in range(len(METHODS)))
    joins = " ".join(f"LEFT JOIN spans s{i} ON s{i}.method='{m}' AND s{i}.value=p.{m}"
                     for i, m in enumerate(METHODS))
    where = "WHERE p.a=? AND p.r=? AND p.b=?" if key is not None else ""
    for row in db.execute(f"""SELECT p.a,p.r,p.b,p.stratum,p.paths,p.n,p.baseline,
                   p.simple,p.hub,p.random,p.graph,p.matched,{limits}
                   FROM pool p {joins} {where} ORDER BY p.a,p.r,p.b""", key or ()):
        scores = dict(zip(METHODS, row[7:12]))
        ranks = {m: list(row[12+2*i:14+2*i]) if scores[m] is not None else None
                 for i,m in enumerate(METHODS)}
        yield row[:3], dict(scores, score=scores["graph"], baseline=row[6], n=row[5],
                            supported=bool(row[5]), paths=row[4], stratum=row[3], ranks=ranks)
