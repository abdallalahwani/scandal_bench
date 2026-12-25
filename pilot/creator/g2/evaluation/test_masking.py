"""Synthetic only. Rebuild real G2 indexes from retained records."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import sqlite3
import tempfile
import unittest

from pilot.creator.g2.schema import Edge, Node, Role, Provenance, Source
from pilot.creator.g2.store import build
from pilot.creator.g2.evaluation.masking import mask

DAY = "2001-02-03"
R = "owns"
ROLES = tuple(Role("org", r, "org") for r in (R,"manages"))


def fact(i, a, b, *reads, role="manages", day=DAY, pin=None):
    return (Edge(i,a,role,b,DAY,DAY,day,reads or (i,)),
            Provenance(sha256((pin or i).encode()).hexdigest(), "/"+i), "registry")


def source(rows):
    keys = sorted({k for e,_,_ in rows for k in (e.source,e.target)})
    return Source(DAY,ROLES,(Node(k,"org",k.split(".")[0]) for k in keys),
                  iter(rows), {"cached_degree": 99})


class Masks(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = root.name
        self.focus = fact("t","x","y","unit",role=R)
        self.keep = [fact("a","x","z"),fact("b","w","y")]

    def test_blind_full_closure_before_store(self):
        rows = self.keep + [self.focus, fact("u","y","x","other"),
                fact("self","p","p","unit","unit2"),
                fact("bridge","k","l","unit2"),
                fact("amb","k.alt","m","other",pin="pin"),
                fact("last","s","t",pin="pin"),
                fact("late","x","z","unit",day="2001-02-04")]
        with mask(source(rows),self.path,relation=R) as (retained,h):
            self.assertEqual(retained.metadata,{})
            self.assertEqual(h.targets,(("x",R,"y"),))
            self.assertEqual(h.audit["retained_rows"],2)
            self.assertIn(("l","k"),h.excluded)
            self.assertIn(("t","s"),h.excluded)
            with closing(sqlite3.connect(":memory:")) as db:
                build(db,retained)
                self.assertEqual({r[0] for r in db.execute("SELECT id FROM edges")},{"a","b"})
                self.assertEqual({r[0] for r in db.execute("SELECT degree FROM nodes")},{1})
                self.assertFalse(db.execute("SELECT 1 FROM observed WHERE source='x' AND target='y'").fetchone())

    def test_public_inactive_blocks_and_order_invariance(self):
        old = replace(self.keep[1][0],start="2001-01-01",end="2001-01-02")
        rows = [self.focus,self.keep[0],(old,*self.keep[1][1:])]
        for stream in (rows,rows[::-1]):
            with mask(source(stream),self.path,relation=R) as (retained,h):
                self.assertEqual(h.audit["retained_rows"],1)
                with closing(sqlite3.connect(":memory:")) as db:
                    build(db,retained)
                    self.assertIsNotNone(db.execute("SELECT 1 FROM observed WHERE source='w' AND target='y'").fetchone())
                    self.assertEqual(db.execute("SELECT count(*) FROM edges").fetchone()[0],1)

    def test_unknown_and_unresolved(self):
        for extra in (fact("bad","a","b",role="same_as"),
                      fact("bad","a","b",day="unknown"), self.focus):
            with self.assertRaises(ValueError):
                with mask(source([self.focus,extra]),self.path,relation=R):
                    self.fail("invalid source yielded")

    def test_one_digest_and_full_selection(self):
        rows = [fact(str(i),"a",str(i),role=R,pin="one") for i in range(5)]
        with mask(source(rows),self.path,relation=R,count=2) as (retained,h):
            self.assertEqual(h.audit["selected"],2)
            self.assertEqual(h.audit["closure_pairs"],5)
            self.assertEqual(h.audit["collateral"],3)
            self.assertEqual(list(retained.facts),[])

    def test_read_and_archive_grain_distinct(self):
        rows = [fact(str(i),"a",str(i),role=R,pin="one") for i in range(5)]
        with mask(source(rows),self.path,relation=R,count=5) as (_,h):
            self.assertTrue(h.audit["shared_source"])
            coverage = {g["dimension"]: g for g in h.audit["coverage"]}
            self.assertEqual(coverage["read"]["distinct"],5)
            self.assertEqual(coverage["raw_pin"]["distinct"],1)
            self.assertEqual(coverage["raw_pin"]["hhi"],1.)
            self.assertEqual(coverage["read"]["hhi"],0.2)
            self.assertEqual(coverage["target"]["removed_share"],1.)

    def test_sampling_unit(self):
        rows = [fact(f"{i}.{j}",a,b,role=R) for i in range(20)
                for j,(a,b) in enumerate([("a",str(i)),(str(i),"a")])]
        keys = []
        for stream in (rows,rows[::-1]):
            with mask(source(stream),self.path,relation=R) as (retained,h):
                keys.append(h.targets)
                self.assertEqual(h.audit["eligible_dyads"],20)
                self.assertEqual(h.audit["collapsed_orientations"],20)
                self.assertEqual(h.audit["closure_pairs"],16)
                self.assertEqual(h.audit["shortfall"],0)
                self.assertEqual(len(list(retained.facts)),8)
        self.assertEqual(keys[0],keys[1])
