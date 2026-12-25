"""Independent read-only audit of a frozen G2 SQLite inventory."""
from contextlib import closing, contextmanager
from hashlib import file_digest, sha256
from pathlib import Path
import sqlite3

from .evidence import day, require


@contextmanager
def frozen(path, digest):
    """Caller supplies the independent database digest and ensures quiescence."""
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), "inventory path")

    def verify():
        require(not any(Path(str(path) + ext).exists() for ext in ("-wal", "-journal")),
                "unsealed database")
        with path.open("rb") as f:
            require(file_digest(f, "sha256").hexdigest() == digest, "inventory pin")

    verify()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1",
                                 uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("BEGIN")
        yield db
    verify()


_MISSING_HISTORY = """SELECT 1 FROM inactive_edges e WHERE NOT EXISTS
    (SELECT 1 FROM observed o WHERE o.source=e.source AND o.target=e.target)"""


def inventory(db, cutoff, roles, partitions):
    """Check the admitted universe. Additional public off-role dyads may be observed."""
    day(cutoff)
    require(type(partitions) is int and 0 < partitions <= 4096, "partitions")
    counts = {}
    for table in ("nodes", "roles", "edges", "inactive_edges", "neighbors", "observed"):
        info = db.execute("SELECT type FROM sqlite_schema WHERE name=?", (table,)).fetchone()
        require(info and info[0] == "table", "expected table")
        counts[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    require([r[0] for r in db.execute("SELECT value FROM meta WHERE key='cutoff'")] == [cutoff],
            "cutoff")
    roles = set(roles)
    require(counts["roles"] == len(roles) and roles and roles == {tuple(r) for r in
            db.execute("SELECT source_kind,relation,target_kind FROM roles")}, "role declarations")

    def reject(query, error, params=()):
        require(db.execute(query + " LIMIT 1", params).fetchone() is None, error)

    def mandatory(table, columns):
        invalid = " OR ".join(f"typeof({k})<>'text' OR trim({k})=''" for k in columns.split())
        reject(f"SELECT 1 FROM {table} WHERE {invalid}", "mandatory " + table)

    mandatory("nodes", "id kind canonical profile")
    mandatory("roles", "source_kind relation target_kind")
    reject("""SELECT 1 FROM nodes WHERE typeof(degree)<>'integer' OR degree<0
              OR typeof(part)<>'integer' OR kind NOT IN
              (SELECT source_kind FROM roles UNION SELECT target_kind FROM roles)""", "node")
    for table, keys in (("nodes", "canonical"), ("nodes", "id"), ("edges", "id"),
                        ("inactive_edges", "id"), ("neighbors", "source,target"),
                        ("observed", "source,target")):
        reject(f"SELECT 1 FROM {table} GROUP BY {keys} HAVING COUNT(*)>1", "duplicate " + keys)
    reject("SELECT id FROM inactive_edges INTERSECT SELECT id FROM edges", "edge overlap")
    signatures = {}
    for table in ("edges", "inactive_edges"):
        mandatory(table, "id source relation target start published reads sha256 locator family")
        reject(f"""SELECT 1 FROM {table} e WHERE source=target OR published>?
              OR (start<=? AND (end IS NULL OR end>=?))<>?
              OR date(start,'+0 days') IS NOT start OR date(published,'+0 days') IS NOT published
              OR (end IS NOT NULL AND (date(end,'+0 days') IS NOT end OR end<start
                                       OR open_evidence IS NOT NULL))
              OR (end IS NULL AND (typeof(open_evidence)<>'text' OR trim(open_evidence)=''))
              OR length(sha256)<>64 OR sha256 GLOB '*[^0-9a-f]*'
              OR json_type(reads)<>'array' OR json_array_length(reads)=0
              OR EXISTS (SELECT 1 FROM json_each(e.reads) WHERE type<>'text' OR trim(value)='')
              OR json_array_length(reads)<>(SELECT count(DISTINCT value) FROM json_each(e.reads))
           """, "date, identity or provenance", (cutoff, cutoff, cutoff, int(table == "edges")))
        for a, r, b, n in db.execute(f"""SELECT a.kind,e.relation,b.kind,count(*) FROM {table} e
                 LEFT JOIN nodes a ON e.source=a.id LEFT JOIN nodes b ON e.target=b.id
                 GROUP BY a.kind,e.relation,b.kind"""):
            require((a, r, b) in roles, "role or endpoint")
            if table == "edges":
                signatures[a, r, b] = n

    reject("""SELECT 1 FROM edges e WHERE NOT EXISTS
              (SELECT 1 FROM neighbors n WHERE n.source=e.source AND n.target=e.target)""",
           "missing adjacency")
    # Subtract both orientations in two passes, avoiding a scan per neighbor of a hub.
    reject("""SELECT source,target FROM neighbors EXCEPT SELECT source,target FROM edges
              EXCEPT SELECT target,source FROM edges""", "extra adjacency")
    for table in ("neighbors", "observed"):
        reject(f"""SELECT 1 FROM {table} a WHERE source=target OR NOT EXISTS
                  (SELECT 1 FROM {table} b WHERE b.source=a.target AND b.target=a.source)""",
               "asymmetric " + table)
    reject("SELECT source FROM observed EXCEPT SELECT id FROM nodes", "unknown observed endpoint")
    reject("SELECT * FROM neighbors EXCEPT SELECT * FROM observed", "unobserved neighbor")
    reject(_MISSING_HISTORY, "unobserved history")
    reject("""SELECT 1 FROM nodes a WHERE degree<>
              (SELECT count(*) FROM neighbors n WHERE n.source=a.id)""", "degree")
    buckets = [0]*partitions
    for key, part in db.execute("SELECT id,part FROM nodes"):
        expected = int(sha256(key.encode()).hexdigest()[:8], 16) % (2**31)
        require(part == expected, "partition key")
        buckets[expected % partitions] += 1
    counts["units"] = db.execute(
        "SELECT count(DISTINCT j.value) FROM edges e,json_each(e.reads) j").fetchone()[0]
    counts["pins"] = db.execute("SELECT count(DISTINCT sha256) FROM edges").fetchone()[0]
    counts["directed_roles"] = db.execute(
        "SELECT count(*) FROM (SELECT DISTINCT source,relation,target FROM edges)").fetchone()[0]
    return dict(counts=counts, signatures=signatures, node_partitions=buckets,
                degrees=dict(db.execute("SELECT degree,count(*) FROM nodes GROUP BY degree")))
