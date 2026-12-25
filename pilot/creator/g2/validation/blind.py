"""Independent union-find check for fully reconciled public G2 observation tables."""
from hashlib import sha256
import json

from .evidence import require


def closure(db, report, count=16, *, parts=8):
    """Linear memory in canonical dyads and disclosure identifiers. No pair joins."""
    audit = report["audit"]
    require(not db.execute("SELECT 1 FROM inactive_edges LIMIT 1").fetchone() and
            not audit["excluded"] and audit["requested_role"] == "controls", "incomplete input")
    roots = {}
    index = {}

    def root(x):
        while roots[x] != x:
            roots[x] = roots[roots[x]]
            x = roots[x]
        return x

    n = 0
    for a,b,pin,units in db.execute("SELECT source,target,sha256,reads FROM edges"):
        n += 1
        pair = tuple(sorted((a,b)))
        roots.setdefault(pair,pair)
        for token in [(0,pin),*((1,u) for u in json.loads(units))]:
            roots[root(pair)] = root(index.setdefault(token,pair))
    priorities = {}
    eligible = 0
    for a,b in db.execute("SELECT DISTINCT source,target FROM edges WHERE relation='controls'"):
        eligible += 1
        raw = json.dumps(["g2-sample-v1",a,"controls",b],separators=(",",":")).encode()
        key = tuple(sorted((a,b)))
        rank = (sha256(raw).digest(),a,b)
        priorities[key] = min(priorities.get(key,rank),rank)
    sample = set(sorted(priorities,key=priorities.get)[:count])
    selected = {root(k) for k in sample}
    hidden = {k for k in roots if root(k) in selected}
    kept = controls = collateral = 0
    retained = sha256()
    for row in db.execute("SELECT * FROM edges ORDER BY id"):
        a,r,b = row[1:4]
        pair = tuple(sorted((a,b)))
        if pair in hidden:
            collateral += pair not in sample
        else:
            encoded = json.dumps(tuple(row),separators=(",",":"),allow_nan=False)
            retained.update((encoded+"\n").encode())
            kept += 1
            controls += r == "controls"
    expected = dict(active_rows=n,input_rows=n,eligible=eligible,eligible_dyads=len(priorities),
                    collapsed_orientations=eligible-len(priorities),public_dyads=len(roots),
                    requested=count,selected=len(sample),shortfall=count-len(sample),
                    closure_pairs=len(hidden),collateral=collateral,retained_rows=kept,
                    retained_role=controls)
    for k,v in expected.items():
        require(type(audit[k]) is int and audit[k] == v, "mask "+k)
    require(audit.get("retained_sha256") == retained.hexdigest(), "masked inventory")
    if sample:
        require(type(parts) is int and 1 <= parts <= 4096 and
                len(audit["partitions"]) == parts, "masked partition count")
        for i,p in enumerate(audit["partitions"]):
            work = p["work"]
            require(type(p["part"]) is int and p["part"] == i and p["complete"] is True
                    and all(type(v) is int and v >= 0 for v in work.values())
                    and work.get("complete") == 1 and work.get("skipped") == 0
                    and work.get("truncated") == 0, "masked partition coverage")
    else:
        require(eligible == 0 and report.get("status") == "no_eligible_target"
                and "partitions" not in audit, "unverified no-work disposition")
    if not controls:
        require(report["performance_available"] is False and report["generated"] == 0,
                "unsupported performance")
    return expected
