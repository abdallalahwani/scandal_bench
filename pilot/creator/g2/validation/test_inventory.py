from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from .inventory import _MISSING_HISTORY, frozen, inventory


D = "2026-01-02"
ROLES = {("firm", "bid", "lot")}


class Inventory(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE meta(key,value);
        CREATE TABLE roles(source_kind,relation,target_kind);
        INSERT INTO roles VALUES('firm','bid','lot');
        CREATE TABLE nodes(id PRIMARY KEY,kind,canonical,degree,profile,part);
        CREATE TABLE edges(id,source,relation,target,start,end,published,reads,sha256,locator,open_evidence,family);
        CREATE TABLE inactive_edges AS SELECT * FROM edges WHERE 0;
        CREATE TABLE neighbors(source,target,PRIMARY KEY(source,target));
        CREATE TABLE observed(source,target,PRIMARY KEY(source,target));
        INSERT INTO meta VALUES('cutoff','2026-01-02');
        INSERT INTO neighbors VALUES('a','b'),('b','a');
        INSERT INTO observed SELECT * FROM neighbors;
        INSERT INTO observed VALUES('a','c'),('c','a');
        """)
        for key, kind, degree in (("a", "firm", 1), ("b", "lot", 1), ("c", "firm", 0)):
            part = int.from_bytes(sha256(key.encode()).digest()[:4], "big") & 0x7fffffff
            db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?)", (key, kind, key, degree, "[]", part))
        for k in ("first", "parallel"):
            db.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (k, "a", "bid", "b", D, D, D, json.dumps(["read"]), "f"*64, "/"+k,
                        None, "fixture"))
        db.execute("INSERT INTO inactive_edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("old", "c", "bid", "b", "2025-12-01", "2026-01-01", D,
                    '["old"]', "e"*64, "/old", None, "fixture"))
        db.execute("INSERT INTO observed VALUES('c','b'),('b','c')")
        db.commit()

    def test_sealed(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"test db.sqlite"
            dest = sqlite3.connect(path)
            self.db.backup(dest)
            dest.close()
            pin = sha256(path.read_bytes()).hexdigest()
            with frozen(path, pin) as db:
                report = inventory(db, D, ROLES, 7)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("DELETE FROM nodes")
            self.assertEqual(report["counts"], dict(nodes=3, roles=1, edges=2, inactive_edges=1,
                                                    neighbors=2, observed=6,
                                                    pins=1, units=1, directed_roles=1))
            self.assertEqual(report["degrees"], {0: 1, 1: 2})
            self.assertEqual(sum(report["node_partitions"]), 3)
            with self.assertRaises(ValueError), frozen(path, "0"*64):
                pass
            Path(str(path)+"-wal").touch()
            with self.assertRaises(ValueError), frozen(path, pin):
                pass

    def test_corruptions(self):
        for sql in ("DELETE FROM neighbors", "UPDATE nodes SET canonical='b'",
                    "UPDATE nodes SET degree=2", "UPDATE nodes SET part=0",
                    "UPDATE edges SET id='parallel'", "UPDATE edges SET end=NULL",
                    "UPDATE edges SET published='2026-01-03'", "UPDATE edges SET end='2026-01-01'",
                    "UPDATE edges SET relation='unapproved'", "UPDATE edges SET sha256='a'",
                    "UPDATE edges SET locator=' '", "UPDATE edges SET reads='[]'",
                    "UPDATE edges SET start='2025-02-30'", "DELETE FROM observed WHERE source='a'",
                    "INSERT INTO neighbors VALUES('a','c'),('c','a')",
                    "UPDATE edges SET source=target,target=source"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                with self.assertRaises(ValueError):
                    inventory(self.db, D, ROLES, 3)
                self.db.rollback()

    def test_mandatory_fields(self):
        fields = "id source relation target start published reads sha256 locator family"
        for table, columns in (("nodes", "id kind canonical degree profile part"),
                               ("edges", fields), ("inactive_edges", fields)):
            for name in columns.split():
                with self.subTest(table=table, name=name):
                    self.db.execute(f"UPDATE {table} SET {name}=NULL WHERE rowid=1")
                    with self.assertRaises(ValueError):
                        inventory(self.db, D, ROLES, 3)
                    self.db.rollback()

    def test_public_history(self):
        # Removing both directions preserves symmetry but hides the prior link.
        for sql in ("DELETE FROM observed WHERE source='c' AND target='b'",
                    "DELETE FROM observed WHERE source IN ('b','c') AND target IN ('b','c')",
                    "UPDATE inactive_edges SET published='2026-01-03'",
                    "UPDATE inactive_edges SET end='2026-01-02'",
                    "UPDATE inactive_edges SET start='2026-01-02'",
                    "UPDATE inactive_edges SET relation='other'",
                    "UPDATE inactive_edges SET id='first'",
                    "UPDATE inactive_edges SET sha256='invalid'",
                    "UPDATE inactive_edges SET end=NULL, start='2026-01-03'",
                    "INSERT INTO neighbors VALUES('c','b'),('b','c')",
                    "INSERT INTO observed VALUES('a','ghost'),('ghost','a')"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                with self.assertRaises(ValueError):
                    inventory(self.db, D, ROLES, 3)
                self.db.rollback()
        self.db.execute("""UPDATE inactive_edges SET start='2026-01-03',end=NULL,
                           open_evidence='/open'""")
        report = inventory(self.db, D, ROLES, 3)
        self.assertEqual(report["degrees"], {0: 1, 1: 2})
        self.assertEqual(report["counts"]["inactive_edges"], 1)

    def test_disjoint_hubs(self):
        db = self.db
        width = 256

        def node(key, kind, degree):
            part = int.from_bytes(sha256(key.encode()).digest()[:4], "big") & 0x7fffffff
            db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?)", (key, kind, key, degree, "[]", part))

        for hub in ("x", "y"):
            node(hub, "lot", width)
            for i in range(width):
                leaf = hub + str(i)
                node(leaf, "firm", 1)
                db.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (leaf, leaf, "bid", hub, D, D, D, json.dumps([leaf, hub]),
                            sha256(hub.encode()).hexdigest(), "/"+leaf, None, "fixture"))
                for table in ("neighbors", "observed"):
                    db.execute(f"INSERT INTO {table} VALUES(?,?),(?,?)", (leaf, hub, hub, leaf))
        db.execute("PRAGMA automatic_index=OFF")
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + _MISSING_HISTORY)]
        self.assertTrue(any("SEARCH o " in line and "source=?" in line and "target=?" in line
                            for line in plan), plan)
        # Abort excessive scans. Only SQLite VM steps are measured.
        intervals = 0

        def budget():
            nonlocal intervals
            intervals += 1
            return intervals > 1000

        db.set_progress_handler(budget, 1000)
        try:
            report = inventory(db, D, ROLES, 7)
        finally:
            db.set_progress_handler(None, 0)
        n = 2 * width
        self.assertEqual(report["counts"], dict(nodes=n+5, roles=1, edges=n+2, inactive_edges=1,
                                               neighbors=2*n+2, observed=2*n+6,
                                               units=n+3, pins=3, directed_roles=n+1))
        self.assertEqual(report["degrees"], {0: 1, 1: n+2, width: 2})
        self.assertEqual(report["signatures"], {("firm", "bid", "lot"): n+2})
        self.assertEqual(sum(report["node_partitions"]), n+5)
