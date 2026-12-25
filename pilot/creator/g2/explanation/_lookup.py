"""Read-only point queries against the G2 SQLite inventory."""
from json import loads

from ...schema import Edge, Provenance
from ._evidence import day, token


def _one(db, sql, key):
    row = db.execute(sql, (key,)).fetchone()
    if row is None:
        raise ValueError("unknown inventory reference")
    return row


def cutoff(db):
    return day(_one(db, "SELECT value FROM meta WHERE key=?", "cutoff")[0])


def fact(db, key, historical=False):
    table = "inactive_edges" if historical else "edges"
    row = db.execute(f"""SELECT id, source, relation, target, start, end, published,
                      reads, sha256, locator, open_evidence, family
                      FROM {table} WHERE id=?""", (key,)).fetchone()
    if row is None:
        if historical:
            raise ValueError("unknown inventory reference")
        return fact(db, key, historical=True)
    reads = loads(token(row[7]))
    if type(reads) is not list:
        raise ValueError("invalid read units")
    return Edge(*row[:7], tuple(reads)), Provenance(*row[8:11]), row[11]


def entities(db, facts):
    nodes = {}
    seen = set()
    for fact_row in facts:
        for key in (fact_row["source"], fact_row["target"]):
            if key in nodes:
                continue
            kind, canonical, degree = _one(
                db, "SELECT kind, canonical, degree FROM nodes WHERE id=?", key)
            if canonical in seen or type(degree) is not int or degree < 0:
                raise ValueError("ambiguous or disconnected inventory node")
            seen.add(canonical)
            nodes[key] = dict(kind=token(kind), canonical=token(canonical), degree=degree)
    return nodes


def validate(db, nodes, facts, proposal):
    """Check the declared signatures and the historical dyad veto."""
    for row in [*facts, proposal]:
        signature = nodes[row["source"]]["kind"], row["relation"], nodes[row["target"]]["kind"]
        if db.execute("SELECT 1 FROM roles WHERE source_kind=? AND relation=? AND target_kind=?",
                      signature).fetchone() is None:
            raise ValueError("undeclared role signature")
    if db.execute("SELECT 1 FROM observed WHERE source=? AND target=?",
                  (proposal["source"], proposal["target"])).fetchone():
        raise ValueError("previously observed pair")
