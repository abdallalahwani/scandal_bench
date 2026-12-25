"""Synthetic software checks. No external files or live records."""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import sqlite3
import unittest

from ..schema import Edge, Node, Provenance, Role, Source, packed
from ..store import build
from . import enumerate_candidates, assess
from .walk import BATCH

DAY = "2026-10-20"
BID = "2026-09-12"
OLD = "2025-01-01"
ROLES = (Role("company","controls","company"), Role("company","bid_for","lot"),
         Role("buyer","contracted_with","company"), Role("company","supplier_of","lot"),
         Role("company","registered_psc","company"))


def fact(id, a, b, rel="controls", *, start=None, published=None, read=None, end=DAY, **kw):
    bid = rel == "bid_for"
    loc = (dict(sole=True,competitive=True,bid_id=id,round="r",submitted=BID,
                available_votes_min=51) if bid else dict(votes_min=51,direct=True))
    unit = read or ("notice" if bid else id)
    edge = Edge(id,a,rel,b,start or (BID if bid else OLD),end,
                published or (BID if bid else OLD),(unit,))
    return edge, Provenance(sha256(unit.encode()).hexdigest(), packed(loc | kw)), "fixture"


def fixture(**kw):
    return [fact("cp","c","p"),fact("ps","p","s"),
            fact("s1","s","L","bid_for"),fact("t1","t","L","bid_for",**kw)]


class Screen(unittest.TestCase):
    def db(self, facts, *, omit_receipt=False):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        ids = {n for f,_,_ in facts for n in (f.source,f.target)}
        nodes = [Node(n, "buyer" if n=="b" else "lot" if n.startswith("L") else "company", n)
                 for n in sorted(ids)]
        build(db,Source(DAY, ROLES, nodes, facts, {}))
        if omit_receipt:
            db.execute("DELETE FROM meta WHERE key='unresolved'")
        db.execute("PRAGMA query_only=ON")
        return db

    def candidates(self, db, parts=1):
        stats = Counter()
        rows = []
        for part in range(parts):
            work = Counter()
            rows.extend(enumerate_candidates(db,part=part,parts=parts,stats=work))
            self.assertEqual(work["complete"], 1)
            stats.update(work)
        self.assertEqual(stats["attempts"],stats["joins"]+stats["skipped"])
        self.assertEqual(stats["joins"],len(rows)+stats["non_simple"])
        return rows, stats

    def screen(self, rows):
        db = self.db(rows)
        c = next(c for c in self.candidates(db)[0] if c.source=="c" and c.target=="t")
        return assess(db,c)

    def test_deep_signed_diagnostic_stays_over_budget(self):
        rows = [fact("cs","c","s"), fact("bs","b","s","contracted_with"),
                fact("bt","b","t","contracted_with")]
        chain = ["c"] + [f"up{i}" for i in range(14)]
        rows.extend(fact(a+b,b,a) for a,b in zip(chain, chain[1:]))
        result = self.screen(rows)
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["supporting_ids"]),14)
        self.assertIn("read_budget",result["reasons"])
        self.assertEqual(result["basis"],"signed_contract")
        self.assertIn("separate_bids_unverified",result["reasons"])
        self.assertEqual(result["before"],result["after"])
        self.assertEqual(result["before"],result["removed"])

    def test_prior_event(self):
        result = self.screen(fixture())
        self.assertEqual(result["reasons"],[])
        self.assertEqual(result["window"],(BID,BID))
        self.assertEqual(result["after"],["check_competition","review_common_control"])
        self.assertEqual(result["before"],result["removed"])
        self.assertEqual(result["reachability"]["after"],dict(count=1,paths=[["ps","cp","@virtual"]]))
        self.assertEqual(result["reachability"]["before"],result["reachability"]["removed"])

    def test_incompatible(self):
        for kw in (dict(available_votes_min=None),dict(available_votes_min=50),
                   dict(submitted=None),dict(competitive=None),dict(sole=False),
                   dict(bid_id="s1"),dict(round="x"),dict(submitted=DAY)):
            with self.subTest(kw=kw):
                a = self.screen(fixture(**kw))
                self.assertTrue(a["reasons"])
                self.assertEqual(a["before"],a["after"])

    def test_ownership(self):
        for kw in (dict(start=BID),dict(published=DAY),dict(votes_min=50),
                   dict(direct=False),dict(read="notice")):
            f = fixture()
            f[0] = fact("cp","c","p",**kw)
            self.assertTrue(self.screen(f)["reasons"])

    def test_contrary(self):
        for evidence in ([fact("qt","q","t")],
                         [fact("qt","q","t"),fact("cq","c","q")],
                         [fact("tc","t","c")],[fact("tc","t","c","registered_psc")],
                         [fact("t2","t","L","bid_for")]):
            self.assertTrue(self.screen(fixture()+evidence)["reasons"])

    def test_historical_controller(self):
        r = self.screen(fixture()+[fact("old","q","t",end=BID)])
        self.assertIn("historical_rights_unresolved",r["reasons"])
        self.assertEqual(r["historical_ids"],["old"])

    def test_budget(self):
        for n in (10,11):
            f = fixture()
            e,p,u = f[0]
            f[0] = replace(e,reads=tuple(map(str,range(n)))),p,u
            self.assertEqual("read_budget" in self.screen(f)["reasons"],n==11)

    def test_mixed_parallel_and_partitions(self):
        f = fixture()+[fact("l2","s","L","supplier_of"),fact("l3","t","L","supplier_of"),
                       fact("b1","b","s","contracted_with"),fact("b2","b","t","contracted_with"),
                       fact("b3","b","t","contracted_with")]
        db = self.db(f)
        rows, stats = self.candidates(db)
        self.assertEqual(stats["parallel_rows"],1)
        self.assertEqual(len(rows),6)
        self.assertCountEqual(rows,self.candidates(self.db(f[::-1]),7)[0])
        for c in rows:
            self.assertEqual(bool(assess(db,c)["reasons"]),c.motif!="common_control")
            with self.assertRaises(ValueError):
                assess(db,replace(c,path=c.path[::-1]))

    def test_wrong_lot_inactive(self):
        for extra in (fact("z","t","L2","bid_for"),fact("z","t","L","bid_for",end=BID),
                      fact("z","t","L","bid_for",published="2027-01-01")):
            self.assertFalse(self.candidates(self.db(fixture()[:-1]+[extra]))[0])

    def test_hub(self):
        for n in (BATCH,BATCH+1):
            f = [fact("a","c","0")]+[fact("x"+str(i),str(i),"L","bid_for") for i in range(n)]
            rows, stats = self.candidates(self.db(f))
            self.assertEqual(stats["attempts"],n-1)
            self.assertEqual(len(rows),n-1)
            self.assertEqual(stats["skipped"],0)
            self.assertFalse(stats["truncated"])

    def test_many_prefixes(self):
        n = BATCH+1
        f = [fact("a"+str(i),"c"+str(i),str(i)) for i in range(n)]
        f += [fact("x"+str(i),str(i),"L","bid_for") for i in range(n)]
        rows, stats = self.candidates(self.db(f))
        self.assertEqual(len(set(rows)), n*(n-1))
        self.assertEqual(stats["prefix_batches"],2)

    def test_unsigned_award(self):
        f = fixture()[:2]+[fact("a","s","L","supplier_of"),fact("b","t","L","supplier_of")]
        db = self.db(f)
        rows, _ = self.candidates(db)
        self.assertEqual(len(rows),2)
        for c in rows:
            a = assess(db,c)
            self.assertEqual(a["basis"], "active_award_only")
            self.assertEqual(a["after"],a["before"])
            self.assertIn("separate_bids_unverified",a["reasons"])
        db = self.db(f+[fact("x","b","s","contracted_with"),fact("y","b","t","contracted_with")])
        self.assertCountEqual([assess(db,c)["basis"] for c in self.candidates(db)[0]],
                              ["active_award_only","signed_contract"]*2)

    def test_bid_scope_conflicts(self):
        for company in ("other","s","t"):
            for end in (DAY,BID):
                f = fixture()+[fact("other",company,"L","bid_for",end=end,sole=False,bid_id="s1")]
                a = self.screen(f)
                self.assertIn("ambiguous_submission",a["reasons"])
                self.assertTrue(a["counterevidence_ids"])
        for kw in (dict(round="other",bid_id="t1"),dict(bid_id="independent"),
                   dict(start=OLD,end=OLD,submitted=OLD,bid_id="s1")):
            self.assertFalse(self.screen(fixture()+[fact("z","other","L","bid_for",**kw)])["reasons"])

    def test_invalid_competing_observation(self):
        self.assertIn("unresolved_observations",self.screen(
            fixture()+[fact("bad","q","t",start="bad")])["reasons"])

    def test_duplicate_keys(self):
        for pair in ('"sole":false,"sole":true','"sole":true,"sole":false'):
            f = fixture()
            e,p,u = f[-1]
            f[-1] = e,replace(p,locator=p.locator.replace('"sole":true',pair)),u
            self.assertTrue(self.screen(f)["reasons"])

    def test_capacity_continuity(self):
        late="2026-09-15"
        for start in (BID,late):
            a = self.screen(fixture(start=start,submitted=late,published=late))
            self.assertEqual("capacity_interval_unverified" in a["reasons"],start==late)
        f = fixture()
        f[2] = fact("s1","s","L","bid_for",start=late,submitted=late,published=late)
        self.assertFalse(self.screen(f)["reasons"])

    def test_no_extra_credit_for_higher_ancestor(self):
        a = self.screen(fixture()+[fact("uc","u","c")])
        self.assertEqual(a["reachability"]["after"],dict(count=1,paths=[["ps","cp","@virtual"]]))
        self.assertIn("uc",a["supporting_ids"])


    def test_receipt_required(self):
        db = self.db(fixture(), omit_receipt=True)
        c = self.candidates(db)[0][0]
        self.assertIn("unresolved_observations",assess(db,c)["reasons"])

    def test_completion_requires_exhaustion(self):
        db = self.db(fixture())
        stats = {}
        stream = enumerate_candidates(db, part=0, parts=1, stats=stats)
        self.assertNotIn("complete", stats)
        next(stream)
        next(stream)
        stream.close()
        self.assertNotIn("complete", stats)
        for part in range(5):
            stats = {}
            list(enumerate_candidates(db, part=part, parts=5, stats=stats))
            self.assertEqual(stats["complete"], 1)
        stats = {}
        with self.assertRaises(ValueError):
            list(enumerate_candidates(db, part=5, parts=5, stats=stats))
        self.assertNotIn("complete", stats)

    def test_no_control_role_finishes(self):
        db = self.db([])
        db.execute("PRAGMA query_only=OFF")
        db.execute("DELETE FROM roles WHERE relation='controls'")
        db.execute("PRAGMA query_only=ON")
        rows, stats = self.candidates(db)
        self.assertEqual(rows, [])
        self.assertEqual(stats["no_control_role"], 1)
        self.assertEqual(stats["complete"], 1)

    def test_exclusive_partition_receipts(self):
        db = self.db(fixture())
        for end in ("unstarted", "interrupted", "exhausted"):
            stats = {}
            stream = enumerate_candidates(db, part=0, parts=1, stats=stats)
            if end == "interrupted":
                next(stream)
                with self.assertRaises(ValueError):
                    enumerate_candidates(db, part=0, parts=1, stats=stats)
                stream.close()
            elif end == "exhausted":
                list(stream)
            with self.assertRaises(ValueError):
                enumerate_candidates(db, part=0, parts=1, stats=stats)
            self.assertEqual("complete" in stats, end == "exhausted")
            stream.close()
