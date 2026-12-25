"""Independent work denominators and typed witness checks for the G2 screen."""
from collections import Counter

from .schema import Role, packed


def domain(db, roles, parts):
    """Count event membership and eligible one/two-control prefixes, without event pairs."""
    counts = [Counter() for _ in range(parts)]
    db.execute("""CREATE TABLE prefix_work(
        part INTEGER, motif TEXT, anchor TEXT, controller TEXT, prefix TEXT,
        attempts INTEGER, expected INTEGER, emitted INTEGER DEFAULT 0,
        PRIMARY KEY(part,motif,anchor,controller,prefix)) WITHOUT ROWID""")
    db.execute("CREATE TEMP TABLE claimed_paths(path TEXT PRIMARY KEY) WITHOUT ROWID")
    if Role("company","controls","company") not in roles:
        return counts
    for signature, motif in (
        (Role("company","bid_for","lot"), "common_control"),
        (Role("company","supplier_of","lot"), "signed_control"),
        (Role("buyer","contracted_with","company"), "buyer_control"),
    ):
        if signature not in roles:
            continue
        buyer = signature.source_kind == "buyer"
        kind = "buyer" if buyer else "lot"
        for i,n in db.execute("SELECT part%?,count(*) FROM nodes WHERE kind=? GROUP BY 1",
                              (parts,kind)):
            counts[i]["anchors"] += n
        anchor, member = ("source","target") if buyer else ("target","source")
        # Each simple control prefix may terminate at any other member except
        # its own ancestors. Compute that domain without joining member pairs.
        query = f"""
        WITH members AS (
          SELECT {anchor} a,{member} m,min(e.id) edge FROM edges e
          JOIN nodes k ON k.id=e.{member} AND k.kind='company'
          WHERE relation=? GROUP BY 1,2),
        groups AS (SELECT a,count(*)-1 others FROM members GROUP BY a HAVING count(*)>1)
        SELECT n.part%?,b.a,b.m,b.edge,g.others FROM groups g
          JOIN members b ON g.a=b.a JOIN nodes n ON n.id=b.a AND n.kind=?"""
        parent_query = """SELECT source,min(e.id) FROM edges e JOIN nodes k
                        ON k.id=e.source AND k.kind='company'
                        WHERE relation='controls' AND target=? GROUP BY source"""
        def prefixes(child):
            for parent, edge in db.execute(parent_query,(child,)):
                yield (parent,), (edge,)
                for top, step in db.execute(parent_query,(parent,)):
                    yield (top,parent), (step,edge)
        for i,a,child,edge,others in db.execute(query,(signature.relation,parts,kind)):
            for ancestors, steps in prefixes(child):
                expected = 0
                if len(set((*ancestors,child))) == len(ancestors)+1:
                    expected = others - sum(db.execute(
                        f"SELECT 1 FROM edges WHERE relation=? AND {anchor}=? AND {member}=? LIMIT 1",
                        (signature.relation,a,key)).fetchone() is not None for key in ancestors)
                db.execute("INSERT INTO prefix_work VALUES(?,?,?,?,?,?,?,0)",
                           (i,motif,a,ancestors[0],packed((*steps,edge)),others,expected))
                counts[i][motif+"_attempts"] += others
                counts[i]["attempts"] += others
    return counts


def claim(db, part, c):
    """Bind even rejected endpoints to a unique, canonical prefix and right member."""
    role = {"common_control":"bid_for","signed_control":"supplier_of",
            "buyer_control":"contracted_with"}.get(c.motif)
    anchor, member = ("source","target") if c.motif=="buyer_control" else ("target","source")
    if not role or c.relation != "controls" or len(c.path) not in (3,4) or c.evidence:
        raise ValueError("Invalid event witness")
    right = db.execute(f"""SELECT {anchor} FROM edges e JOIN nodes n
        ON n.id=e.{member} AND n.kind='company'
        WHERE e.id=? AND e.{member}=? AND e.relation=? AND e.id=(
        SELECT min(r.id) FROM edges r WHERE r.source=e.source
          AND r.target=e.target AND r.relation=e.relation)""",(c.path[-1],c.target,role)).fetchone()
    if not right or not db.execute("""UPDATE prefix_work SET emitted=emitted+1
        WHERE part=? AND motif=? AND anchor=? AND controller=? AND prefix=?""",
        (part,c.motif,right[0],c.source,packed(c.path[:-1]))).rowcount:
        raise ValueError("Unexpected anchor or control prefix")
    if not db.execute("INSERT OR IGNORE INTO claimed_paths VALUES(?)",(packed(c.path),)).rowcount:
        raise ValueError("Duplicate canonical witness")


def check_work(expected, actual):
    mandatory = {"truncated","joins","attempts","skipped","non_simple","emitted_paths"}
    if not mandatory <= actual.keys() or actual.get("complete") != 1 or actual["truncated"] or actual["skipped"]:
        raise ValueError("Missing partition completion")
    for key in ("anchors","attempts","common_control_attempts","signed_control_attempts",
                "buyer_control_attempts"):
        if expected[key] != actual.get(key,0):
            raise ValueError("Incomplete anchor coverage")


def premise_errors(c, rows, paths, reads):
    """A single minimal semantic witness. Higher common ancestors are not extra inquiries."""
    errors = set()
    if c.motif != "common_control":
        return {"structural_only"}
    if (c.relation != "controls" or len(c.path) not in (3,4) or c.evidence
            or paths != {(*reversed(c.path[:-2]),"@virtual")}):
        errors.add("unbound_virtual_path")
    node = c.source
    seen, pins, chain = set(), set(), {node}
    for key in c.path[:-2]:
        row = rows[key]
        if (row["source"] != node or row["relation"] != "controls"
                or row["target"] in chain):
            errors.add("control_direction")
        node = row["target"]
        chain.add(node)
        if seen & reads[key] or row["sha256"] in pins:
            errors.add("dependent_control_chain")
        seen.update(reads[key])
        pins.add(row["sha256"])
    left, right = (rows[k] for k in c.path[-2:])
    if (left["source"] != node or right["source"] != c.target
            or left["target"] != right["target"] or c.target in chain):
        errors.add("wrong_bid_scope")
    for key in c.path[-2:]:
        if rows[key]["relation"] != "bid_for":
            errors.add("wrong_bid_scope")
        if seen & reads[key] or rows[key]["sha256"] in pins:
            errors.add("dependent_control_and_bids")
    return errors
