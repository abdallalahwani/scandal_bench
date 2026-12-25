"""Synthetic normalized stores only. No discovery job or external inputs."""
from fractions import Fraction
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from . import _COMMON, _pool, _rows, score
from ._numeric import decode, encode, wire


def store():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE nodes(id TEXT PRIMARY KEY,canonical TEXT,degree INTEGER,kind TEXT,profile TEXT);
        CREATE TABLE roles(source_kind,relation,target_kind);
        INSERT INTO roles VALUES ('a','r','b'),('same','r','same'),('x','r','x');
        CREATE TABLE observed(source,target,PRIMARY KEY(source,target)) WITHOUT ROWID;
        CREATE TABLE edges(id TEXT PRIMARY KEY,source,target);
        CREATE TABLE neighbors(source,target,PRIMARY KEY(source,target)) WITHOUT ROWID;
        CREATE TABLE proposals(source,relation,target,PRIMARY KEY(source,relation,target));
        CREATE TABLE witnesses(source,relation,target,path,interior);
    """)
    return db


def path(db, tag, extra=0):
    a,p,s,b = [c+str(tag) for c in "apsb"]
    edges = [(a,p),(p,s),(b,s)] + [(s, "extra"+s+str(i)) for i in range(extra)]
    for i,(u,v) in enumerate(edges):
        db.execute("INSERT INTO edges VALUES(?,?,?)", (a+str(i),u,v))
        db.execute("INSERT INTO neighbors VALUES(?,?),(?,?)", (u,v,v,u))
    for u in (a,p,s,b):
        degree = sum(u in e for e in edges)
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?)", (u,u,degree,u[0],"[]"))
    db.execute("INSERT INTO proposals VALUES(?,?,?)", (a,"r",b))
    db.execute("INSERT INTO witnesses VALUES(?,?,?,?,?)",
               (a,"r",b,wire([a+"0",a+"1",a+"2"]),wire([p,s])))


class Tests(TestCase):
    def db(self):
        db = store()
        self.addCleanup(db.close)
        return db

    def empty(self, db):
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='scores'").fetchone())

    def test_oracle_and_reordered_witnesses(self):
        seen = []
        for order in (range(4), reversed(range(4))):
            db = self.db()
            for i in order:
                path(db,i,i)
            db.execute("INSERT INTO witnesses SELECT * FROM witnesses")
            stats = score(db, expected=(4,8))
            self.assertEqual((stats["duplicates"],stats["common_probes"]),(4,4))
            self.assertEqual(stats["distinct_paths"], 4)
            values = [Fraction(1,2*(2+i)) for i in range(4)]
            rows = list(db.execute("SELECT * FROM scores ORDER BY source"))
            for i, row in enumerate(rows):
                mean = (sum(values)-values[i])/3
                self.assertEqual(row["score"], float(values[i]))
                self.assertEqual(row["baseline"], float(mean))
                self.assertEqual(row["matched"], float(values[i]-mean))
                self.assertEqual((row["n"],row["simple"],row["hub"]), (3,0,2))
                self.assertEqual(json.loads(row["ranks"])["simple"], [1,4])
            seen.append((stats["pool_sha256"],rows))
        self.assertEqual(*seen)

    def test_no_witness_only_in_completed_blind_pool(self):
        db = self.db()
        path(db,0)
        path(db,1)
        db.execute("DELETE FROM witnesses WHERE source='a1'")
        for expected in ((2,2),(1,1),(2,1),None,(False,1)):
            with self.assertRaises(ValueError):
                score(db, expected=expected)
            self.empty(db)
        stats = score(db, expected=(2,1),structural=False)
        self.assertEqual(stats["zero_paths"],1)
        self.assertEqual([tuple(x) for x in db.execute(
            "SELECT score,matched FROM scores ORDER BY source")],[(0.25,0.25),(0,-0.25)])

    def test_distinct_roles_and_collision(self):
        db = self.db()
        for i in range(3):
            path(db,i)
        db.execute("UPDATE nodes SET profile='other' WHERE id='a2'")
        with patch(__package__+".priority", return_value=0):
            stats = score(db, expected=(3,3))
        self.assertEqual(stats["matched_population"],2)
        for row in db.execute("SELECT * FROM scores"):
            ranks = json.loads(row["ranks"])
            self.assertEqual(ranks["random"], [1,3])
            self.assertEqual(ranks["matched"], [1,2] if row["n"] else None)
            self.assertEqual(row["matched"],0 if row["n"] else None)

    def test_dyad_orientation_average(self):
        db = self.db()
        for i in range(3):
            path(db,i)
        db.execute("UPDATE nodes SET kind='same' WHERE kind='b' OR kind='a'")
        db.execute("INSERT INTO proposals VALUES('b1','r','a1')")
        score(db,expected=(4,3),structural=False)
        for a,n,baseline in db.execute("SELECT source,n,baseline FROM scores"):
            self.assertEqual(n,2)
            self.assertEqual(baseline, 0.25 if a.endswith("1") else 0.1875)

    def test_reject_invalid_inputs(self):
        for sql in ("DELETE FROM roles", "DELETE FROM edges", "DELETE FROM proposals",
                    "UPDATE witnesses SET interior='[\"p0\",\"a0\"]'",
                    "INSERT INTO observed VALUES('a0','b0')"):
            db = self.db()
            path(db,0)
            db.execute(sql)
            with self.assertRaises(ValueError):
                score(db,expected=(1,1))
            self.empty(db)

    def test_rollback_mid_output_and_no_reuse(self):
        db = self.db()
        path(db,0)
        handles = []
        def broken(scratch):
            handles.append(scratch)
            yield next(_rows(scratch))
            raise sqlite3.OperationalError("simulated full disk")
        with patch(__package__+"._rows",broken), self.assertRaises(sqlite3.OperationalError):
            score(db,expected=(1,1))
        self.empty(db)
        with self.assertRaises(sqlite3.ProgrammingError):
            handles[0].execute("SELECT 1")
        self.assertTrue(db.in_transaction)
        score(db,expected=(1,1))
        with self.assertRaises(sqlite3.OperationalError):
            score(db,expected=(1,1))
        self.assertEqual(db.execute("SELECT count(*) FROM scores").fetchone()[0],1)

    def test_exhaustive_rational_ranks(self):
        # The first mean is exactly 1/3 = (1/2 + 1/6)/2. Several other
        # decompositions also give 1/3, across different endpoint strata.
        specs = [(3,), (2,), (6,), (6,6), (4,12), (3,6), (9,9,9)]
        values = [sum(Fraction(1,d) for d in ds) for ds in specs]
        deltas = []
        for i, ds in enumerate(specs):
            peers = [x for j,x in enumerate(values) if j != i and len(specs[j]) == len(ds)]
            deltas.append(values[i]-sum(peers)/len(peers) if peers else None)
        self.assertEqual(deltas[0], 0)
        for reverse in (False, True):
            db = self.db()
            for i, ds in enumerate(specs):
                a,b = f"a{i}",f"b{i}"
                db.execute("INSERT INTO proposals VALUES(?,?,?)",(a,"r",b))
                for u in (a,b):
                    db.execute("INSERT INTO nodes VALUES(?,?,?,?,?)",(u,u,len(ds),u[0],"[]"))
                for j,d in enumerate(reversed(ds) if reverse else ds):
                    m = f"m{i}:{j}"
                    db.execute("INSERT INTO nodes VALUES(?, ?, ?, 'middle','[]')",(m,m,d))
                    for u in (a,b,*(m+str(z) for z in range(d-2))):
                        db.execute("INSERT INTO neighbors VALUES(?,?),(?,?)",(m,u,u,m))
                        db.execute("INSERT INTO edges VALUES(?,?,?)",(u+"-"+m,u,m))
                    db.execute("INSERT INTO witnesses VALUES(?,?,?,?,?)",
                               (a,"r",b,wire([a+"-"+m,b+"-"+m]),wire([m])))
            score(db,expected=(len(specs),sum(map(len,specs))))
            for i,row in enumerate(db.execute("SELECT * FROM scores ORDER BY source")):
                for name, column, vector in (("graph","score",values),("matched","matched",deltas)):
                    v = vector[i]
                    rank = json.loads(row["ranks"])[name]
                    if v is None:
                        self.assertIsNone(row[column])
                        self.assertIsNone(rank)
                    else:
                        others = [x for x in vector if x is not None]
                        self.assertEqual(row[column],float(v))
                        self.assertEqual(rank,[1+sum(x>v for x in others),sum(x>=v for x in others)])

    def test_disk_roundtrip_and_binary64_tie(self):
        db = self.db()
        db.row_factory = None
        _pool.initialize(db)
        base = Fraction(1,3)
        tiny = Fraction(1,10**90)
        for i, value in enumerate((base, base+tiny)):
            db.execute("""INSERT INTO pool(id,a,r,b,stratum,dyad,simple,hub,random)
                       VALUES(?,?,'r','t','s',?,0,2,1)""", (i,str(i),str(i)))
            db.execute("INSERT INTO path VALUES(?,?,?)",(i,"m",encode(value)))
        _pool.finalize(db)
        for i,(key,row) in enumerate(_pool.read(db)):
            self.assertEqual(key[0],str(i))
            self.assertEqual(row["ranks"]["graph"],[1,2])
            self.assertEqual(row["matched"],float(tiny if i else -tiny))
            self.assertEqual(row["ranks"]["matched"],[2-i,2-i])
        for x in (Fraction(-2**20000,3),Fraction(1,2**20000)):
            raw = db.execute("SELECT ?",(encode(x),)).fetchone()[0]
            self.assertEqual(decode(raw),x)
        with self.assertRaises(ZeroDivisionError):
            decode("1/0")

    def test_four_hops_and_shared_middle(self):
        db = self.db()
        path(db,0)
        db.execute("INSERT INTO nodes VALUES('q','q',2,'q','[]')")
        db.execute("UPDATE nodes SET degree=3 WHERE id IN ('p0','s0')")
        db.execute("INSERT INTO edges VALUES('x','q','s0'),('y','p0','q')")
        db.execute("INSERT INTO neighbors VALUES('p0','q'),('q','p0'),('s0','q'),('q','s0')")
        db.execute("INSERT INTO witnesses VALUES('a0','r','b0',?,?)",
                   (wire(["a00","y","x","a02"]),wire(["p0","q","s0"])))
        stats = score(db,expected=(1,2))
        self.assertEqual(stats["witness_hops"],7)
        row = db.execute("SELECT score,simple,paths FROM scores").fetchone()
        self.assertEqual(tuple(row),(float(Fraction(1,9)+Fraction(1,18)),0,2))

    def test_empty_completed_stream(self):
        db = self.db()
        stats = score(db,expected=(0,0))
        self.assertEqual(stats["opportunities"],0)
        self.assertEqual(db.execute("SELECT count(*) FROM scores").fetchone()[0],0)

    def test_no_product_or_candidate_cap(self):
        db = self.db()
        size = 10_002
        db.executemany("INSERT INTO nodes VALUES(?,?,1,'x','[]')",
                       ((str(i),str(i)) for i in range(size)))
        db.executemany("INSERT INTO neighbors VALUES(?, 'h'),('h', ?)",
                       ((str(i),str(i)) for i in range(size)))
        db.execute("INSERT INTO nodes VALUES('h','h',?,'hub','[]')",(size,))
        db.executemany("INSERT INTO proposals VALUES('0','r',?)",
                       ((str(i),) for i in range(1,size)))
        plan = [r[-1] for r in db.execute("EXPLAIN QUERY PLAN "+_COMMON,("0","1"))]
        self.assertEqual(sum("SEARCH" in p for p in plan),2,plan)
        stats = score(db,expected=(size-1,0),structural=False)
        self.assertEqual(stats["common_probes"],size-1)
        self.assertEqual(db.execute("SELECT sum(simple) FROM scores").fetchone()[0],size-1)
