"""External-memory disclosure closure on canonical dyads and shared units.

No topology, candidate features or scores enter this module. Operate only on
a fresh private SQLite connection owned by the evaluation context.
"""
from hashlib import sha256
from ..schema import packed


def pair_key(a, b):
    return packed(sorted((a, b)))


def sample_priority(a, role, b):
    return sha256(packed(["g2-sample-v1", a, role, b]).encode()).digest()


class Excluded:
    """Post-score membership lookup. Do not pass this object to any scorer."""
    def __init__(self, db):
        self.db = db

    def __contains__(self, pair):
        return self.db.execute(
            "SELECT 1 FROM hidden WHERE key=?", (pair_key(*pair),)
        ).fetchone() is not None


def initialize(db):
    db.executescript("""
        CREATE TABLE links(pair TEXT NOT NULL, unit TEXT NOT NULL,
                           PRIMARY KEY(pair,unit)) WITHOUT ROWID;
        CREATE TABLE eligible(a TEXT NOT NULL, role TEXT NOT NULL, b TEXT NOT NULL,
                              PRIMARY KEY(a,role,b)) WITHOUT ROWID;
        CREATE TABLE roots(pair TEXT PRIMARY KEY) WITHOUT ROWID;
        CREATE TABLE hidden(key TEXT PRIMARY KEY) WITHOUT ROWID;
    """)


def add_links(db, pair, units):
    # Units must be namespaced separately from pair_key JSON arrays.
    db.executemany("INSERT OR IGNORE INTO links VALUES(?,?)",
                   ((pair, unit) for unit in units))


def close(db, count):
    """Sample without replacement and visit each unit and pair at most once."""
    db.create_function("priority", 3, sample_priority, deterministic=True)
    db.execute("""CREATE TABLE representatives AS
        SELECT a,role,b,digest FROM (
          SELECT a,role,b,priority(a,role,b) digest,
                 row_number() OVER (PARTITION BY min(a,b),max(a,b)
                                     ORDER BY priority(a,role,b),a,role,b) i
          FROM eligible) WHERE i=1""")
    selected = tuple(db.execute("""
        SELECT a,role,b FROM representatives ORDER BY digest,a,role,b LIMIT ?
    """, (count,)))
    if not selected:
        return selected
    db.executemany("INSERT OR IGNORE INTO roots VALUES(?)",
                   ((pair_key(a,b),) for a,_,b in selected))
    # Two indexed incidence joins, never a product of records sharing a unit.
    db.executescript("""
        CREATE INDEX by_unit ON links(unit,pair);
        WITH RECURSIVE connected(key, is_pair) AS (
            SELECT pair, 1 FROM roots
            UNION
            SELECT l.unit, 0 FROM connected c JOIN links l ON l.pair=c.key
            WHERE c.is_pair=1
            UNION
            SELECT l.pair, 1 FROM connected c JOIN links l ON l.unit=c.key
            WHERE c.is_pair=0
        )
        INSERT INTO hidden SELECT key FROM connected WHERE is_pair=1;
    """)
    return selected
