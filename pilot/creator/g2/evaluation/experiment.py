"""Mask, rebuild, enumerate, score, then join truth. Private aggregate results only."""
from contextlib import closing
import sqlite3
from hashlib import sha256
from collections import defaultdict, Counter
from functools import lru_cache
from ..schema import packed
from .funnel import summarize
from time import monotonic

from .comparison import comparison, MAX_POOL
from .masking import mask

METHODS = ("simple","hub","random","graph","matched")


def _profile(db, node):
    row = db.execute("SELECT degree,kind,profile FROM nodes WHERE id=?", (node,)).fetchone()
    return tuple(row) if row else None


def _verify_profile(db,node):
    actual = _profile(db,node)
    if not actual:
        raise ValueError("unknown matched endpoint")
    unique = set()
    typed = Counter()
    for direction,x,y in (("in","target","source"),("out","source","target")):
        for role,kind,peer in db.execute(f"""
                SELECT DISTINCT e.relation,n.kind,e.{y} FROM edges e
                JOIN nodes n ON n.id=e.{y} WHERE e.{x}=?""",(node,)):
            unique.add(peer)
            typed[direction,role,kind] += 1
    expected = (len(unique),actual[1],packed([(*k,n) for k,n in sorted(typed.items())]))
    if actual != expected:
        raise ValueError("stale masked profile")
    return expected


def _funnel(db, targets, pool, result):
    for stage, keys in (("selected", targets), ("generated", pool),
                        ("recovered", (k for k in targets if k in pool)),
                        ("comparable", (k for k,d in zip(targets,result.get("details",()))
                                        if d["status"] == "paired"))):
        for a, _, b in keys:
            for side, node in (("source", a), ("target", b)):
                profile = _profile(db,node)
                degree = profile[0] if profile else None
                band = None if degree is None else (str(degree) if degree < 2 else
                    "2-9" if degree < 10 else "10-99" if degree < 100 else "100+")
                yield dict(stage=stage+"_"+side, category=band,
                           scope=profile[1] if profile else None,
                           entity=sha256(node.encode()).hexdigest())


def _frozen(db, holdout, relation, score):
    verify = lru_cache(maxsize=200000)(lambda node: _verify_profile(db,node))
    pool = {}
    peers = defaultdict(set)
    for a,r,b in db.execute("SELECT source,relation,target FROM proposals ORDER BY 1,2,3"):
        if r != relation or (a,r,b) in pool:
            raise ValueError("mixed or duplicated recovery pool")
        if len(pool) >= MAX_POOL:
            return dict(status="truncated", performance_available=False, reason="pool_limit")
        strata = packed((r,verify(a),verify(b)))
        group = sha256(strata.encode("ascii")).hexdigest()
        pool[a,r,b] = group
        peers[group].add(tuple(sorted((a,b))))
    paths = db.execute("SELECT count(*) FROM witnesses").fetchone()[0]
    work = score(db, expected=(len(pool),paths),seed=0,structural=False)
    if work.get("truncated"):
        return dict(status="truncated", performance_available=False, scoring=work)
    if list(pool) != [tuple(x) for x in db.execute(
            "SELECT source,relation,target FROM proposals ORDER BY 1,2,3")]:
        raise ValueError("scoring mutated pool")
    scores = {}
    for row in db.execute("""SELECT source,relation,target,stratum,n,simple,hub,random,score,matched
                              FROM scores ORDER BY 1,2,3"""):
        key = tuple(row[:3])
        if key not in pool or key in scores or not row[3]:
            raise ValueError("invalid scored key or stratum")
        if pool[key] != row[3] or row[4] != len(peers[row[3]])-1:
            raise ValueError("inconsistent masked matching")
        if (row[4] == 0) != (row[-1] is None) or any(x is None for x in row[5:-1]):
            raise ValueError("unexpected score coverage")
        scores[key] = dict(zip(METHODS,row[5:],strict=True))
    if len(scores) != len(pool):
        raise ValueError("incomplete scoring")
    result = comparison(pool,scores,holdout.targets,holdout.excluded,methods=METHODS,
                        complete=True, shared_source=holdout.audit["shared_source"])
    result["scoring"] = work
    result["funnel"] = summarize(_funnel(db,holdout.targets,pool,result),
                                 max_rows=2*MAX_POOL+1024,max_entities=2*MAX_POOL+1024)
    return result


def experiment(source, workdir, *, relation, generate, count=16, parts=8):
    """Use a fresh raw Source and an independent typed generator for one relation."""
    from .. import controls, discovery, store
    if type(parts) is not int or not 1 <= parts <= 4096:
        raise ValueError("invalid partition count")
    start = monotonic()
    with mask(source,workdir,relation=relation,count=count) as (masked,private):
        audit = private.audit
        audit["cutoff"] = source.cutoff
        audit["mask_seconds"] = monotonic()-start
        with closing(sqlite3.connect("")) as db:
            db.execute("PRAGMA temp_store=FILE")
            db.execute("PRAGMA cache_size=-32768")
            audit["store"] = store.build(db,masked)
            retained = sha256()
            for row in db.execute("SELECT * FROM edges ORDER BY id"):
                retained.update((packed(tuple(row)) + "\n").encode("utf-8"))
            audit["retained_sha256"] = retained.hexdigest()
            if not private.targets:
                result = dict(status="no_eligible_target", generated=0, performance_available=False)
            else:
                partitions, rejected = discovery._enumerate(db,set(masked.roles),parts,generate)
                audit.update(partitions=partitions,rejected=rejected)
                if len(partitions) != parts or any(p["work"].get("truncated") for p in partitions):
                    result = dict(status="truncated",performance_available=False)
                else:
                    result = _frozen(db,private,relation,controls.score)
            audit["store_bytes"] = (db.execute("PRAGMA page_count").fetchone()[0] *
                                    db.execute("PRAGMA page_size").fetchone()[0])
        return dict(relation=relation,audit=audit,seconds=monotonic()-start,**result)
