"""Host-only global comparisons on a complete G2 observation store."""
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
import json
import sqlite3

from . import _pool
from ._numeric import encode, priority, weight, wire


_COMMON = """SELECT count(*) FROM neighbors small CROSS JOIN neighbors large
    WHERE small.source=? AND large.source=? AND large.target=small.target"""
_OUTPUT = """CREATE TABLE scores(
    source TEXT,relation TEXT,target TEXT,score REAL,simple INTEGER,hub INTEGER,
    random INTEGER,n INTEGER,baseline REAL,matched REAL,paths INTEGER,
    stratum TEXT,ranks TEXT,PRIMARY KEY(source,relation,target)) WITHOUT ROWID"""


def _tokens(seq):
    return all(type(x) is str and x and x.strip() == x and "\x00" not in x for x in seq)


def _populate(db, scratch, seed):
    @lru_cache(maxsize=8192)
    def node(key):
        row = db.execute("SELECT canonical,degree,kind,profile FROM nodes WHERE id=?", (key,)).fetchone()
        if row is None or type(row[1]) is not int or row[1] < 0:
            raise ValueError("invalid or missing global node")
        return tuple(row)

    @lru_cache(maxsize=8192)
    def edge(identifier):
        row = db.execute("SELECT source,target FROM edges WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("inactive or missing edge")
        return tuple(row)

    @lru_cache(maxsize=1024)
    def declared(left, relation, right):
        return db.execute("""SELECT 1 FROM roles
            WHERE source_kind=? AND relation=? AND target_kind=?""",
            (left, relation, right)).fetchone() is not None

    probes = count = witnesses = hops = 0
    for a, role, b in db.execute("SELECT source,relation,target FROM proposals ORDER BY 1,2,3"):
        if not _tokens((a, role, b)) or a == b:
            raise ValueError("invalid opportunity")
        if db.execute("SELECT 1 FROM observed WHERE source=? AND target=?", (a,b)).fetchone():
            raise ValueError("observed endpoint pair")
        x, y = node(a), node(b)
        if not declared(x[2], role, y[2]):
            raise ValueError("undeclared role signature")
        if x[0] == y[0]:
            raise ValueError("unresolved endpoint alias")
        profiles = wire((role, x[1:], y[1:]))
        stratum = sha256(profiles.encode("ascii")).hexdigest()
        probes += min(x[1], y[1])
        simple = db.execute(_COMMON, (a,b) if x[1] <= y[1] else (b,a)).fetchone()[0]
        scratch.execute("""INSERT INTO pool(a,r,b,stratum,dyad,simple,hub,random)
            VALUES(?,?,?,?,?,?,?,?)""", (a,role,b,stratum,wire(sorted((a,b))),simple,
                                         x[1]+y[1],priority(seed,x[0],role,y[0])))
        count += 1

    for a, role, b, path, interior in db.execute(
            "SELECT source,relation,target,path,interior FROM witnesses"):
        found = scratch.execute("SELECT id FROM pool WHERE a=? AND r=? AND b=?",
                                (a,role,b)).fetchone()
        if not found:
            raise ValueError("witness outside universe")
        ids, middle = json.loads(path), json.loads(interior)
        if (type(ids) is not list or type(middle) is not list or not 1 <= len(middle) <= 7
                or len(ids) != len(middle)+1 or not _tokens(ids) or not _tokens(middle)):
            raise ValueError("malformed path")
        chain = [a,*middle,b]
        if len(set(chain)) != len(chain):
            raise ValueError("repeated vertex")
        for u, v, eid in zip(chain, chain[1:], ids):
            if edge(eid) not in ((u,v),(v,u)):
                raise ValueError("path does not match observed edges")
        value = weight([node(k)[1] for k in middle])
        scratch.execute("INSERT INTO path VALUES(?,?,?) ON CONFLICT(id,middle) DO NOTHING",
                        (found[0], wire(middle), encode(value)))
        witnesses += 1
        hops += len(ids)
    return dict(examined=count, witnesses=witnesses, witness_hops=hops,
                common_probes=probes, node_lookups=node.cache_info().misses,
                edge_lookups=edge.cache_info().misses)


def _rows(scratch):
    for key, row in _pool.read(scratch):
        yield (*key, row["score"], row["simple"], row["hub"], row["random"], row["n"],
               row["baseline"], row["matched"], row["paths"], row["stratum"], wire(row["ranks"]))


def score(db, *, expected, seed=0, structural=True):
    """Score one frozen population. Never read outcomes or modify the graph."""
    if (type(expected) is not tuple or len(expected) != 2
            or any(type(x) is not int or x < 0 for x in expected)
            or type(structural) is not bool):
        raise ValueError("need completed proposal and witness counts")
    priority(seed, "", "", "")
    db.execute("SAVEPOINT g2_score")
    try:
        db.execute(_OUTPUT)
        with closing(sqlite3.connect("")) as scratch:
            _pool.initialize(scratch)
            stats = _populate(db, scratch, seed)
            if (stats["examined"], stats["witnesses"]) != expected:
                raise ValueError("incomplete opportunity or witness stream")
            stats.update(_pool.finalize(scratch))
            if structural and stats["zero_paths"]:
                raise ValueError("missing structural witness")
            stats["structural_only"] = structural
            stats["duplicates"] = stats["witnesses"] - stats["distinct_paths"]
            stats["seed"] = seed
            stats["scratch_bytes"] = (scratch.execute("PRAGMA page_count").fetchone()[0] *
                                      scratch.execute("PRAGMA page_size").fetchone()[0])
            db.executemany("INSERT INTO scores VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", _rows(scratch))
            if db.execute("SELECT count(*) FROM scores").fetchone()[0] != stats["examined"]:
                raise ValueError("incomplete score output")
        db.execute("RELEASE g2_score")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK TO g2_score")
            db.execute("RELEASE g2_score")
        raise
    return stats
