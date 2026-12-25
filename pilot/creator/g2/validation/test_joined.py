"""Synthetic G2 only. Run against the assembled software modules."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ..schema import Edge, Node, Provenance, Role, Source
from ..discovery import discover
from ..evaluation import mask
from .coverage import check_work, populations
from .evidence import masked_ids
from .inventory import inventory
from .receipt import reconcile

D = "2025-04-01"
BID = "2025-03-01"
PRE = "2025-02-01"
ROLES = (Role("company", "controls", "company"), Role("company", "bid_for", "lot"),
         Role("buyer", "procures", "lot"))


def sample():
    nodes, facts = [], []
    def add(k, a, role, b, start, unit, **fields):
        e = Edge(k, a, role, b, start, D, start, (unit,))
        p = Provenance(sha256(unit.encode()).hexdigest(), json.dumps(fields))
        facts.append((e, p, "synthetic"))
    for i in "0123":
        nodes.extend(Node(x+i, "company", x+i) for x in "cst")
        nodes.append(Node("l"+i,"lot","l"+i))
        add("right"+i,"c"+i,"controls","s"+i,PRE,"register"+i,direct=True,votes_min=60)
        for j in "st":
            add(j+i,j+i,"bid_for","l"+i,BID,"notice"+i,bid_id=j,round=i,
                competitive=True,sole=True,submitted=BID,available_votes_min=60)
        if i != "0":
            nodes.append(Node("b"+i,"buyer","b"+i))
            add("buyer"+i,"b"+i,"procures","l"+i,BID,"notice"+i)
    return Source(D, ROLES, tuple(nodes), tuple(facts), {})


class Joined(unittest.TestCase):
    def test_control_frontier(self):
        from .evidence import common_delta
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE edges(id,source,relation,target PRIMARY KEY)")
            def extend(lo,hi):
                db.executemany("INSERT INTO edges VALUES(?,?,'controls',?)",
                               [(f"e{i}",str(i+1),str(i)) for i in range(lo,hi)])
            extend(0,14)
            self.assertEqual(common_delta(db,"1","0","right"),{("e0","@virtual")})
            with self.assertRaisesRegex(ValueError,"wrong inverse"):
                common_delta(db,"1","0","right",remove="e13")
            extend(14,127)
            self.assertEqual(common_delta(db,"1","0","right"),{("e0","@virtual")})
            db.execute("UPDATE edges SET source='0' WHERE target='126'")
            with self.assertRaisesRegex(ValueError,"cycle"):
                common_delta(db,"1","0","right")
            db.execute("UPDATE edges SET source='127' WHERE target='126'")
            extend(127,128)
            with self.assertRaisesRegex(ValueError,"node limit"):
                common_delta(db,"1","0","right")

    def test_positive(self):
        src = sample()
        for parts in (1, 7):
            with self.subTest(parts=parts), closing(sqlite3.connect(":memory:")) as db:
                r = discover(src, db, parts=parts, top=5)
                self.assertEqual(check_work(db, r["partitions"]), 4)
                self.assertEqual(populations(db)["crossing_pairs"], 4)
                g = inventory(db, D, {(x.source_kind,x.relation,x.target_kind) for x in ROLES}, parts)
                self.assertEqual(g["counts"]["edges"], 15)
                self.assertEqual(r["counts"]["eligible"], 1, r["vetoes"])
                row = r["ranked"][0]
                self.assertEqual((row["candidate"]["source"],row["candidate"]["target"]), ("c0","t0"))
                self.assertEqual(row["controls"]["simple"], 0)
                self.assertEqual(row["controls"]["n"], 3)
                self.assertAlmostEqual(row["controls"]["score"], .25)
                self.assertAlmostEqual(row["controls"]["baseline"], 1/6)
                self.assertEqual(reconcile(db,r,parts,5)["ranked"], [2])

    def test_no_backdating(self):
        src = sample()
        facts = tuple((replace(e,start=D,published=D),p,f) if e.relation=="controls"
                      else (e,p,f) for e,p,f in src.facts)
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(replace(src, facts=facts), db, parts=2)
            self.assertEqual((r["counts"]["witnesses"], r["counts"]["eligible"]), (4,0))
            self.assertFalse(r["ranked"])

    def test_blind(self):
        src = sample()
        with TemporaryDirectory() as tmp, mask(src, tmp, relation="bid_for", count=1) as (visible, held):
            keys = [e.id for e,_,_ in src.facts if (e.source,e.relation,e.target) in held.targets]
            removed = masked_ids(src.nodes,src.facts,D,keys)
            self.assertIn(len(removed), (2,3))
            self.assertEqual({e.id for e,_,_ in visible.facts}, {e.id for e,_,_ in src.facts}-removed)

    def test_award_and_signed_distinct(self):
        src = sample()
        roles = ROLES + (Role("company", "supplier_of", "lot"),
                         Role("buyer", "contracted_with", "company"))
        award = tuple((replace(e, relation="supplier_of"),p,f)
                      if e.relation == "bid_for" else (e,p,f) for e,p,f in src.facts)
        signed = tuple((replace(e, relation="contracted_with",source="b1",target=e.source,id="sig"+e.id),p,f)
                       for e,p,f in award if e.target=="l1" and e.relation=="supplier_of")
        for links in ((),signed):
            with closing(sqlite3.connect(":memory:")) as db:
                r = discover(replace(src, roles=roles, facts=award+links),db,parts=3)
                self.assertEqual(r["counts"]["witnesses"],4+int(bool(links)))
                self.assertEqual(r["counts"]["eligible"],0)
                self.assertEqual(r["coverage"]["roles"].get("contracted_with",0),len(links))
                self.assertEqual(r["coverage"]["roles"]["supplier_of"],8)
                reconcile(db,r,3,20)

    def test_mutations(self):
        from copy import deepcopy
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(sample(), db, parts=3)
            for path, substitute in (
                (("partitions",0,"part"),1),
                (("partitions",0,"complete"),False),
                (("replay","prefix_work"),"0"*64),
                (("ranked",0,"candidate","source"),"substituted"),
                (("near_misses",0,"explanation","facts",0,"locator"),"bad"),
                (("near_misses",0,"metrics","reads"),13),
                (("replay","edges"),"0"*64),
                (("truncated",),True),
                (("event_review",0,"witnesses"),99),
                (("vetoes","fake"),1),
                *[(( "contrasts",k),99) for k in r["contrasts"]],
                *[(("coverage",k),{}) if isinstance(v,dict) else (("coverage",k),-1)
                  for k,v in r["coverage"].items()],
            ):
                changed = deepcopy(r)
                at = changed
                for k in path[:-1]:
                    at = at[k]
                at[path[-1]] = substitute
                with self.subTest(path=path), self.assertRaises(ValueError):
                    reconcile(db,changed,3,20)

    def test_restoration_and_unrelated_path(self):
        from .evidence import common_delta
        from .receipt import _top
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(sample(),db,parts=3)
            self.assertEqual(common_delta(db,"c0","s0","t0"),{("right0","@virtual")})
            with self.assertRaises(ValueError):
                common_delta(db,"c0","s0","t0",remove="right0")
            decision = dict(db.execute("SELECT * FROM decisions WHERE eligible").fetchone())
            ev = json.loads(decision["evaluation"])
            state = ev["assessment"]["reachability"]["after"]
            state["paths"].append(["right1","@virtual"])
            state["count"] += 1
            decision["evaluation"] = json.dumps(ev)
            with self.assertRaises(ValueError):
                _top(db,decision,r["ranked"][0])
            ev = json.loads(db.execute("SELECT evaluation FROM decisions WHERE eligible").fetchone()[0])
            for state in ev["assessment"]["reachability"].values():
                state["paths"].append(["s0","t0"])
                state["count"] += 1
            decision["evaluation"] = json.dumps(ev)
            with self.assertRaisesRegex(ValueError,"reach contrast"):
                _top(db,decision,r["ranked"][0])
            db.execute("UPDATE edges SET target='t0',source='c0' WHERE id='right1'")
            with self.assertRaises(ValueError):
                common_delta(db,"c0","s0","t0")

    def test_placebo(self):
        src = sample()
        scores = []
        for valid in (True,False):
            records = []
            for e,p,f in src.facts:
                if not valid and e.id=="t0":
                    fields = json.loads(p.locator)
                    del fields["available_votes_min"]
                    p = replace(p, locator=json.dumps(fields))
                records.append((e,p,f))
            with closing(sqlite3.connect(":memory:")) as db:
                r = discover(replace(src,facts=tuple(records)),db,parts=5)
                self.assertEqual(r["counts"]["eligible"],int(valid))
                scores.append(list(map(tuple,db.execute("SELECT * FROM scores ORDER BY source"))))
                reconcile(db,r,5,20)
        self.assertEqual(*scores)

    def test_masked_features(self):
        src = sample()
        def visible(source):
            with TemporaryDirectory() as tmp, mask(source,tmp,relation="bid_for",count=1) as (v,h):
                nodes = tuple(v.nodes)
                facts = tuple(v.facts)
                with closing(sqlite3.connect(":memory:")) as db:
                    discover(replace(v,nodes=nodes,facts=facts),db,parts=2)
                    output = tuple(tuple(map(tuple,db.execute(
                        "SELECT * FROM "+table+" ORDER BY 1,2"))) for table in
                        ("nodes","edges","observed","neighbors","proposals","scores"))
                return h.targets,nodes,facts,output
        original = visible(src)
        facts = tuple((e,replace(p,locator="hidden"),f)
                      if (e.source,e.relation,e.target) in original[0] else (e,p,f)
                      for e,p,f in src.facts)
        self.assertNotEqual(src.facts, facts)
        self.assertEqual(original,visible(replace(src,facts=facts)))

    def test_complex_prefixes(self):
        src = sample()
        template,p,f = src.facts[0]
        extra = tuple((replace(template,source=a,target=b,id="x"+str(i)),p,f)
                      for i,(a,b) in enumerate([("c0","s0"),("c1","s0"),("s0","c0")]))
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(replace(src,facts=src.facts+extra),db,parts=11)
            # s0 has c0, c1 and cyclic s0->c0->s0. Three other lots have one each.
            self.assertEqual(check_work(db,r["partitions"]),6)
            self.assertEqual(sum(t["work"]["non_simple"] for t in r["partitions"]),1)

    def test_partition_swap(self):
        from .receipt import partitions
        src = sample()
        template,p,f = src.facts[0]
        extra = tuple((replace(template,source="c"+i,target="t"+i,id="other"+i),p,f)
                      for i in "0123")
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(replace(src,facts=src.facts+extra),db,parts=11)
            partitions(db,r,11)
            a,b = db.execute("SELECT rowid,part FROM rejections GROUP BY part LIMIT 2").fetchall()
            db.execute("UPDATE rejections SET part=CASE rowid WHEN ? THEN ? ELSE ? END "
                       "WHERE rowid IN (?,?)",(a[0],b[1],a[1],a[0],b[0]))
            with self.assertRaisesRegex(ValueError,"rejected owner"):
                partitions(db,r,11)

    def test_skewed_count_and_rank(self):
        # Count large disjoint hubs without expanding their participant pairs.
        from .coverage import attempts
        from .receipt import _events
        with closing(sqlite3.connect(":memory:")) as db:
            r = discover(sample(),db,parts=8)
            for i in range(2):
                for j in range(512):
                    name = f"peer{i}_{j}"
                    db.execute("INSERT INTO nodes(id,canonical,kind,degree,part,profile) "
                               "VALUES(?,?,'company',1,0,'[]')",(name,name))
                    db.execute("""INSERT INTO edges SELECT ?,?,relation,target,start,end,published,
                                reads,sha256,locator,open_evidence,family FROM edges WHERE id=?""",
                               (name,name,"s"+str(i)))
            steps = 0

            def limit():
                nonlocal steps
                steps += 1
                return steps > 1200

            db.set_progress_handler(limit,1000)
            try:
                buckets = attempts(db,8)
                self.assertEqual(sum(x["common_control_attempts"] for x in buckets),1028)
            finally:
                db.set_progress_handler(None,0)
            db.rollback()
            # Duplicate retained decision records across many alternate witnesses for
            # one event. Limit the ranked display, never its accounting denominator.
            db.execute("ALTER TABLE decisions RENAME TO original")
            db.execute("CREATE TABLE decisions AS SELECT * FROM original")
            db.execute("""WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t WHERE n<1000)
                        INSERT INTO decisions SELECT original.* FROM original,t WHERE original.eligible""")
            r["event_review"][0]["witnesses"] += 1000
            steps = 0
            db.set_progress_handler(limit,1000)
            try:
                self.assertEqual(_events(db,r,20),4)
            finally:
                db.set_progress_handler(None,0)

    def test_retained_identity(self):
        from .blind import closure
        from ..store import build
        src = sample()

        def digest(db):
            h = sha256()
            for row in db.execute("SELECT * FROM edges ORDER BY id"):
                h.update((json.dumps(list(row),separators=(",",":"))+"\n").encode())
            return h.hexdigest()

        with TemporaryDirectory() as tmp, mask(src,tmp,relation="controls",count=1) as (visible,held):
            with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as v:
                build(db,src)
                build(v,visible)
                audit = dict(partitions=[dict(part=i,complete=True,work=dict(
                complete=1,skipped=0,truncated=0)) for i in range(8)], active_rows=15,input_rows=15,eligible=4,eligible_dyads=4,
                             collapsed_orientations=0,public_dyads=15,requested=1,selected=1,
                             shortfall=0,closure_pairs=1,collateral=0,retained_rows=14,
                             retained_role=3,excluded={},requested_role="controls",
                             retained_sha256=digest(v))
                r = dict(audit=audit)
                self.assertEqual(closure(db,r,1)["retained_rows"],14)
                missing = next(row for row in db.execute("SELECT * FROM edges")
                               if tuple(row[1:4]) in held.targets)
                v.execute("DELETE FROM edges WHERE id=(SELECT min(id) FROM edges WHERE relation='controls')")
                v.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",tuple(missing))
                work = audit["partitions"][3]["work"]
                for name,value in (("complete",0),("complete",True),("complete",1.0),
                                   ("skipped",False),("skipped",None),("truncated",0.0)):
                    old = work[name]
                    work[name] = value
                    with self.assertRaisesRegex(ValueError,"masked partition coverage"):
                        closure(db,r,1)
                    work[name] = old
                audit["retained_sha256"] = digest(v)
                with self.assertRaisesRegex(ValueError,"masked inventory"):
                    closure(db,r,1)

    def test_prefix_replay(self):
        from .receipt import logical
        with closing(sqlite3.connect(":memory:")) as db:
            report = discover(sample(),db,parts=4)
            replay = report["replay"]
            logical(db,replay)
            absent = {k:v for k,v in replay.items() if k!="prefix_work"}
            with self.assertRaisesRegex(ValueError,"prefix replay missing"):
                logical(db,absent)
            db.execute("DELETE FROM prefix_work")
            with self.assertRaisesRegex(ValueError,"prefix digest"):
                logical(db,replay)
            db.rollback()
            db.execute("DROP TABLE prefix_work")
            with self.assertRaises(TypeError):
                reconcile(db,report,4,20,check_hashes=False)
            with self.assertRaisesRegex(ValueError,"prefix replay missing"):
                reconcile(db,report,4,20)
            for r in (absent,replay):
                with self.assertRaisesRegex(ValueError,"prefix replay missing"):
                    logical(db,r)

    def test_no_work(self):
        from .blind import closure
        from ..store import build
        src = sample()
        with closing(sqlite3.connect(":memory:")) as db:
            build(db,replace(src,facts=()))
            audit = dict(active_rows=0,input_rows=0,eligible=0,eligible_dyads=0,excluded={},
                         requested_role="controls",collapsed_orientations=0,public_dyads=0,
                         requested=16,selected=0,shortfall=16,closure_pairs=0,collateral=0,
                         retained_rows=0,retained_role=0,retained_sha256=sha256().hexdigest())
            result = dict(audit=audit,status="no_eligible_target",generated=0,performance_available=False)
            self.assertEqual(closure(db,result)["eligible"],0)
            for invalid in (dict(result,status="completed"),
                            dict(result,audit=dict(audit,partitions=[]))):
                with self.assertRaises(ValueError):
                    closure(db,invalid)
