"""One-pass private raw ingest and purge before invoking any graph constructor."""
from collections import Counter
from contextlib import contextmanager, closing
from dataclasses import dataclass
from json import loads
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import sqlite3

from ..schema import Edge, Node, Provenance, Role, Source, packed
from ..store import _alias, _day, _invalid, _text, _types
from .closure import Excluded, add_links, close, initialize, pair_key
from .comparison import MAX_TARGETS


@dataclass(frozen=True)
class Holdout:
    targets: tuple
    excluded: Excluded
    audit: dict


def _load(db, source, relation):
    kinds, roles = _types(source.roles)
    if not _day(source.cutoff) or not any(r.relation == relation for r in roles):
        raise ValueError("invalid cutoff or undeclared relation")
    db.executescript("""
        PRAGMA cache_size=-32768;
        PRAGMA temp_store=FILE;
        CREATE TABLE node(id TEXT PRIMARY KEY,kind TEXT,c TEXT,ok INT) WITHOUT ROWID;
        CREATE TABLE raw(id TEXT PRIMARY KEY,pair TEXT,a TEXT,r TEXT,b TEXT,
            payload TEXT, active INT) WITHOUT ROWID;
        CREATE TABLE identifiers(id TEXT PRIMARY KEY) WITHOUT ROWID;
    """)
    initialize(db)
    for n in source.nodes:
        if not isinstance(n, Node) or not all(map(_text,(n.id,n.kind,n.canonical))):
            raise ValueError("invalid node")
        if not db.execute("INSERT OR IGNORE INTO node VALUES(?,?,?,?)",
                          (n.id,n.kind,n.canonical,int(n.kind in kinds))).rowcount:
            if db.execute("SELECT kind,c FROM node WHERE id=?",(n.id,)).fetchone() != (n.kind,n.canonical):
                raise ValueError("conflicting identity")
    db.execute("CREATE INDEX aliases ON node(c)")
    db.execute("UPDATE node SET ok=0 WHERE c IN (SELECT c FROM node GROUP BY c HAVING COUNT(*)>1)")
    db.execute("CREATE TABLE exposure(pair TEXT, family TEXT, role TEXT, a TEXT, b TEXT, pin TEXT, reads TEXT)")
    totals, rejected = Counter(), Counter()
    for e,p,family in source.facts:
        totals["input_rows"] += 1
        if (not isinstance(e, Edge) or not all(map(_text,(e.id,e.source,e.relation,e.target)))
                or not _day(e.published)):
            raise ValueError("unresolved identity or publication")
        if not db.execute("INSERT OR IGNORE INTO identifiers VALUES(?)",(e.id,)).rowcount:
            raise ValueError("duplicate identifier")
        if e.published > source.cutoff:
            rejected["future_publication"] += 1
            continue
        if (_alias(e.relation) or not isinstance(p, Provenance)
                or not _text(p.sha256) or not re.fullmatch("[a-f0-9]{64}",p.sha256)
                or type(e.reads) is not tuple or not e.reads or not all(map(_text,e.reads))
                or len(set(e.reads)) != len(e.reads) or not _text(p.locator) or not _text(family)):
            raise ValueError("unresolved alias or disclosure lineage")
        endpoints = db.execute("""SELECT a.c,b.c,a.kind,b.kind,a.ok,b.ok
            FROM node a JOIN node b ON b.id=? WHERE a.id=?""",(e.target,e.source)).fetchone()
        if endpoints is None:
            raise ValueError("unknown endpoint")
        a,b,ka,kb,oka,okb = endpoints
        pair = pair_key(a,b)
        add_links(db,pair,["sha:"+p.sha256, *("read:"+u for u in e.reads)])
        if not oka or not okb or a==b:
            rejected["ambiguous_or_self"] += 1
            continue
        reason = _invalid(e,p,family)
        if not reason and (e.start > source.cutoff or (e.end and e.end < source.cutoff)):
            reason = "inactive"
        if not reason and Role(ka,e.relation,kb) not in roles:
            reason = "invalid_role"
        if reason:
            rejected[reason] += 1
        elif e.relation == relation:
            db.execute("INSERT OR IGNORE INTO eligible VALUES(?,?,?)",(a,relation,b))
        if not reason:
            db.execute("INSERT INTO exposure VALUES(?,?,?,?,?,?,?)",
                       (pair,family,e.relation,a,b,p.sha256,packed(e.reads)))
        payload = packed([e.start,e.end,e.published,e.reads,p.sha256,p.locator,p.open_evidence,family])
        db.execute("INSERT INTO raw VALUES(?,?,?,?,?,?,?)",
                   (e.id,pair,a,e.relation,b,payload,int(not reason)))
    return dict(input_rows=totals["input_rows"], excluded=dict(sorted(rejected.items())))


def _coverage(db):
    """Grouped disk scans. Count each read incidence separately from archive pins."""
    db.execute("ALTER TABLE exposure ADD COLUMN dropped INTEGER")
    db.execute("UPDATE exposure SET dropped=pair IN hidden")
    summary = []
    for dimension,key,extra in (("source","a",""),("target","b",""),
                                ("raw_pin","pin",""),("read","unit.value",",json_each(reads) unit")):
        for family,role,n,removed,distinct,absent,affected,top,squares in db.execute(f"""
            SELECT family,role,sum(n),sum(lost),count(*),sum(lost=n),sum(lost>0),
                   max(n),sum(1.0*n*n) FROM (
              SELECT family,role,{key} AS bucket,count(*) n,sum(dropped) lost
              FROM exposure{extra} GROUP BY family,role,bucket
            ) GROUP BY family,role ORDER BY family,role"""):
            summary.append(dict(dimension=dimension,family=family,role=role,
                                incidences=n,removed=removed,removed_share=removed/n,
                                distinct=distinct,fully_removed=absent,affected=affected,
                                top_share=top/n,hhi=squares/(n*n)))
    return summary


def _facts(db):
    for key,a,r,b,payload in db.execute("SELECT id,a,r,b,payload FROM raw ORDER BY id"):
        start,end,published,reads,sha,loc,opened,family = loads(payload)
        yield Edge(key,a,r,b,start,end,published,tuple(reads)),Provenance(sha,loc,opened),family


@contextmanager
def mask(source, workdir, *, relation, count=16):
    """Yield (masked Source, private Holdout) while the temporary store exists.

    Raw aliases must be independently resolved. Every disclosure family/version
    must share a read token or pin. No raw metadata or cached features survive.
    """
    if type(count) is not int or not 1 <= count <= MAX_TARGETS:
        raise ValueError("invalid sample bound")
    with TemporaryDirectory(dir=workdir) as tmp, closing(sqlite3.connect(Path(tmp)/"mask.db")) as db:
        audit = _load(db,source,relation)
        targets = close(db,count)
        def scalar(query, args=()):
            return db.execute(query,args).fetchone()[0]
        audit.update(eligible=scalar("SELECT COUNT(*) FROM eligible"), requested=count,
                     selected=len(targets), closure_pairs=scalar("SELECT COUNT(*) FROM hidden"),
                     active_rows=scalar("SELECT COUNT(*) FROM raw WHERE active=1"),
                     collateral=scalar("""SELECT COUNT(*) FROM raw WHERE active=1 AND
                         pair IN hidden AND pair NOT IN roots"""))
        audit["eligible_dyads"] = scalar("SELECT COUNT(*) FROM representatives")
        audit["collapsed_orientations"] = audit["eligible"] - audit["eligible_dyads"]
        audit["shortfall"] = count-len(targets)
        audit["public_dyads"] = scalar("SELECT count(DISTINCT pair) FROM links")
        audit["closure_share"] = (audit["closure_pairs"]/audit["public_dyads"]
                                  if audit["public_dyads"] else None)
        audit["coverage"] = _coverage(db)
        audit["shared_source"] = bool(db.execute("""SELECT 1 FROM links WHERE pair IN hidden GROUP BY unit
                          HAVING count(*)>1 LIMIT 1""").fetchone())
        audit["requested_role"] = relation
        audit["mask_policy"] = "public canonical dyad + shared read + raw pin transitive closure"
        db.execute("DELETE FROM raw WHERE pair IN hidden")
        audit.update(retained_rows=scalar("SELECT COUNT(*) FROM raw WHERE active=1"),
                     retained_role=scalar("SELECT COUNT(*) FROM raw WHERE active=1 AND r=?", (relation,)))
        db.execute("CREATE TABLE remaining(id TEXT PRIMARY KEY) WITHOUT ROWID")
        db.execute("INSERT OR IGNORE INTO remaining SELECT a FROM raw")
        db.execute("INSERT OR IGNORE INTO remaining SELECT b FROM raw")
        audit["mask_bytes"] = scalar("PRAGMA page_count") * scalar("PRAGMA page_size")
        db.commit()
        nodes = (Node(i,k,i) for i,k in db.execute(
            "SELECT c,kind FROM node WHERE ok=1 AND c IN remaining ORDER BY c"))
        yield Source(source.cutoff, source.roles, nodes, _facts(db), {}), Holdout(
            targets, Excluded(db), audit)
