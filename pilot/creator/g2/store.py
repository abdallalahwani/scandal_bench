"""One-pass input, disk-backed global inventory for G2."""

from collections import Counter
from datetime import date
from itertools import groupby
import re
import sqlite3

from .schema import Edge, Node, Provenance, Role, Source, packed, partition_key


_EDGE_TABLE = """CREATE TABLE {}(id TEXT PRIMARY KEY, source TEXT NOT NULL, relation TEXT NOT NULL,
        target TEXT NOT NULL, start TEXT NOT NULL, end TEXT, published TEXT NOT NULL,
        reads TEXT NOT NULL, sha256 TEXT NOT NULL, locator TEXT NOT NULL,
        open_evidence TEXT, family TEXT NOT NULL) WITHOUT ROWID"""

_TABLES = (
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    """CREATE TABLE nodes(id TEXT PRIMARY KEY, kind TEXT NOT NULL, canonical TEXT NOT NULL,
        degree INTEGER NOT NULL DEFAULT 0, profile TEXT NOT NULL DEFAULT '[]',
        part INTEGER NOT NULL) WITHOUT ROWID""",
    """CREATE TABLE roles(source_kind TEXT, relation TEXT, target_kind TEXT,
        PRIMARY KEY(source_kind,relation,target_kind)) WITHOUT ROWID""",
    _EDGE_TABLE.format("edges"),
    _EDGE_TABLE.format("inactive_edges"),
    """CREATE TABLE observed(source TEXT, target TEXT,
        PRIMARY KEY(source,target)) WITHOUT ROWID""",
    """CREATE TABLE neighbors(source TEXT, target TEXT,
        PRIMARY KEY(source,target)) WITHOUT ROWID""",
    "CREATE TABLE _g2_ids(id TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE TABLE _g2_excluded(id TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE TABLE _g2_aliases(id TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE INDEX nodes_canonical ON nodes(canonical)",
)

_INDEXES = (
    "CREATE INDEX nodes_kind_part ON nodes(kind,part,id)",
    "CREATE INDEX edges_role ON edges(relation,source,target)",
    "CREATE INDEX edges_source ON edges(source,relation,target)",
    "CREATE INDEX edges_target ON edges(target,relation,source)",
    "CREATE INDEX inactive_source ON inactive_edges(source,relation,target)",
    "CREATE INDEX inactive_target ON inactive_edges(target,relation,source)",
)

_PROFILE = """
SELECT e.source AS id, 'out' AS direction, e.relation, n.kind, COUNT(DISTINCT e.target)
FROM edges e JOIN nodes n ON n.id=e.target
GROUP BY e.source,e.relation,n.kind
UNION ALL
SELECT e.target, 'in', e.relation, n.kind, COUNT(DISTINCT e.source)
FROM edges e JOIN nodes n ON n.id=e.source
GROUP BY e.target,e.relation,n.kind
"""


def _text(value):
    return isinstance(value, str) and bool(value) and value.strip() == value and "\x00" not in value


def _identifier(value):
    # Reachability paths reserve this marker for the proposed link only.
    return _text(value) and value != "@virtual"


def _day(value):
    if not _text(value) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _alias(label):
    return re.sub("[^a-z0-9]", "", label.casefold()) in {
        "alias", "aliasof", "aliases", "isaliasof", "aka", "alsoknownas",
        "sameas", "owlsameas", "sameentity", "sameentityas", "equivalentto",
    }


def _types(declared):
    if not isinstance(declared, tuple) or not declared:
        raise ValueError("Missing role declarations")
    kinds = set()
    for role in declared:
        if not isinstance(role, Role) or not all(map(_identifier, (
                role.source_kind, role.relation, role.target_kind))):
            raise ValueError("Malformed role")
        for kind in (role.source_kind, role.target_kind):
            words = re.sub(r"([a-z])([A-Z])", r"\1_\2", kind).casefold()
            if _alias(kind) or re.search(
                    r"(?:^|[^a-z0-9])(?:file|filing|document|disclosure|notice|source|"
                    r"record|page|report|read|attachment|pdf|doc|alias(?:es)?)s?(?:$|[^a-z0-9])",
                    words):
                raise ValueError("Non-entity kind")
            kinds.add(kind)
    roles = set(declared)
    if len(roles) != len(declared):
        raise ValueError("Duplicate role")
    return kinds, roles


def _invalid(edge, pin, family):
    if not _day(edge.start) or (edge.end is not None and not _day(edge.end)):
        return "invalid_date"
    if edge.end is not None and edge.end < edge.start:
        return "invalid_interval"
    if (not isinstance(pin, Provenance) or not _text(pin.sha256)
            or not re.fullmatch("[0-9a-f]{64}", pin.sha256)
            or not _text(pin.locator) or not _text(family)):
        return "invalid_provenance"
    if ((edge.end is None and not _text(pin.open_evidence))
            or (edge.end is not None and pin.open_evidence is not None)):
        return "invalid_open_evidence"
    if (not isinstance(edge.reads, tuple) or not edge.reads
            or not all(map(_identifier, edge.reads)) or len(set(edge.reads)) != len(edge.reads)):
        return "invalid_reads"
    return None


def _inventory(db, source, counts, rejected):
    kinds, roles = _types(source.roles)
    db.executemany("INSERT INTO roles VALUES(?,?,?)",
                   ((r.source_kind, r.relation, r.target_kind) for r in source.roles))
    for node in source.nodes:
        counts["input_nodes"] += 1
        if not isinstance(node, Node) or not all(map(_identifier, (node.id, node.kind, node.canonical))):
            raise ValueError("Invalid node declaration")
        inserted = db.execute(
            "INSERT OR IGNORE INTO nodes(id,kind,canonical,part) VALUES(?,?,?,?)",
            (node.id, node.kind, node.canonical, partition_key(node.id)))
        if not inserted.rowcount:
            previous = db.execute("SELECT kind,canonical FROM nodes WHERE id=?", (node.id,))
            if tuple(previous.fetchone()) != (node.kind, node.canonical):
                raise ValueError("Conflicting node declarations")
            counts["duplicate_nodes"] += 1
        elif node.kind not in kinds:
            db.execute("INSERT INTO _g2_excluded VALUES(?)", (node.id,))

    db.execute("""INSERT OR IGNORE INTO _g2_excluded
        SELECT id FROM nodes WHERE canonical IN
        (SELECT canonical FROM nodes GROUP BY canonical HAVING COUNT(*)>1)""")

    for edge, pin, family in source.facts:
        counts["input_edges"] += 1
        if not isinstance(edge, Edge) or not all(map(_identifier, (
                edge.id, edge.source, edge.target, edge.relation))):
            raise ValueError("Invalid fact identity")
        if not db.execute("INSERT OR IGNORE INTO _g2_ids VALUES(?)", (edge.id,)).rowcount:
            raise ValueError("Duplicate edge identifier")
        if not _day(edge.published):
            rejected["unknown_publication"] += 1
            continue
        if edge.published > source.cutoff:
            rejected["future_publication"] += 1
            continue

        a, b = edge.source, edge.target
        if a == b:
            rejected["self"] += 1
            continue
        endpoints = db.execute(
            "SELECT a.kind,b.kind FROM nodes a,nodes b WHERE a.id=? AND b.id=?", (a, b)
        ).fetchone()
        if endpoints is None:
            rejected["missing_endpoint"] += 1
            continue
        # A published pair blocks proposals even when its evidence cannot
        # support traversal. Unknown and future publications never reach here.
        db.execute("INSERT OR IGNORE INTO observed VALUES(?,?),(?,?)", (a, b, b, a))
        reason = _invalid(edge, pin, family)
        if reason:
            rejected[reason] += 1
            continue
        if _alias(edge.relation):
            # Only declared, unambiguous identities can establish an alias.
            # Stage separately so alias chains are independent of input order.
            if db.execute("SELECT 1 FROM _g2_excluded WHERE id IN (?,?)", (a, b)).fetchone():
                rejected["excluded_endpoint"] += 1
                continue
            db.execute("INSERT OR IGNORE INTO _g2_aliases VALUES(?),(?)", (a, b))
            rejected["alias"] += 1
            continue
        if Role(endpoints[0], edge.relation, endpoints[1]) not in roles:
            rejected["invalid_role"] += 1
            continue
        inactive = edge.start > source.cutoff or (edge.end is not None and edge.end < source.cutoff)
        table = "inactive_edges" if inactive else "edges"
        db.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (edge.id, a, edge.relation, b, edge.start, edge.end, edge.published,
                    packed(edge.reads), pin.sha256, pin.locator, pin.open_evidence, family))

    # Aliases can occur last. Reconcile globally before counting or partitioning.
    db.execute("INSERT OR IGNORE INTO _g2_excluded SELECT id FROM _g2_aliases")
    db.execute("DROP TABLE _g2_aliases")
    for table in ("edges", "inactive_edges", "observed"):
        excluded = db.execute(f"""DELETE FROM {table} WHERE source IN _g2_excluded
                                  OR target IN _g2_excluded""").rowcount
        if excluded and table != "observed":
            rejected["excluded_endpoint"] += excluded
    for future, total in db.execute(
            "SELECT start > ?, COUNT(*) FROM inactive_edges GROUP BY 1", (source.cutoff,)):
        rejected["future_start" if future else "expired"] += total
    counts["excluded_nodes"] = db.execute("DELETE FROM nodes WHERE id IN _g2_excluded").rowcount
    db.execute("DROP TABLE _g2_ids")
    db.execute("DROP TABLE _g2_excluded")


def _global_features(db):
    for sql in _INDEXES:
        db.execute(sql)
    db.execute("INSERT OR IGNORE INTO neighbors SELECT source,target FROM edges")
    db.execute("INSERT OR IGNORE INTO neighbors SELECT target,source FROM edges")
    db.execute("""UPDATE nodes SET degree=(
        SELECT COUNT(*) FROM neighbors WHERE source=nodes.id)""")
    # Materialize grouped rows before mutating nodes, avoiding cursor instability.
    db.execute("CREATE TABLE _g2_profile AS " + _PROFILE)
    rows = db.execute("SELECT * FROM _g2_profile ORDER BY 1,2,3,4")
    for key, group in groupby(rows, key=lambda row: row[0]):
        db.execute("UPDATE nodes SET profile=? WHERE id=?",
                   (packed([row[1:] for row in group]), key))
    db.execute("DROP TABLE _g2_profile")
    db.execute("CREATE INDEX nodes_match ON nodes(kind,degree,profile,id)")


def build(db: sqlite3.Connection, source: Source) -> dict:
    """Create an inventory once. Roll back partial builds without committing a caller's work."""
    db.row_factory = sqlite3.Row
    if not _day(source.cutoff):
        raise ValueError("Invalid cutoff")
    counts = dict(input_nodes=0, input_edges=0, duplicate_nodes=0)
    rejected = Counter()
    db.execute("SAVEPOINT g2_inventory")
    try:
        for sql in _TABLES:
            db.execute(sql)
        db.execute("INSERT INTO meta VALUES('cutoff',?)", (source.cutoff,))
        _inventory(db, source, counts, rejected)
        unresolved = sum(n for key,n in rejected.items()
                         if key not in {"expired", "future_start", "future_publication"})
        db.execute("INSERT INTO meta VALUES('unresolved',?)", (str(unresolved),))
        db.execute("INSERT INTO meta VALUES('rejections',?)", (packed(dict(rejected)),))
        _global_features(db)
        for table in ("nodes", "roles", "edges", "inactive_edges", "neighbors", "observed"):
            counts[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        db.execute("RELEASE g2_inventory")
    except BaseException:
        db.execute("ROLLBACK TO g2_inventory")
        db.execute("RELEASE g2_inventory")
        raise
    return {"counts": counts, "rejections": dict(sorted(rejected.items()))}
