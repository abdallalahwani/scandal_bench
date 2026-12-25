import sqlite3
import unittest

from pilot.creator.g2.evaluation.closure import Excluded, add_links, close, initialize, pair_key


class Closure(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect("")
        self.addCleanup(self.db.close)
        initialize(self.db)

    def test_chain_cycle_and_order(self):
        db = self.db
        db.execute("INSERT INTO eligible VALUES('a','r','b')")
        for a,b,units in (("a","b",["1"]), ("c","c",["1","2"]),
                          ("d","e",["2","3"]), ("b","a",["4"]),
                          ("x","y",["4","3"]), ("p","q",["5"])):
            add_links(db, pair_key(a,b), units)
        self.assertEqual(close(db, 3), (("a","r","b"),))
        excluded = Excluded(db)
        for pair in (("a","b"),("e","d"),("y","x"),("c","c")):
            self.assertIn(pair, excluded)
        self.assertNotIn(("p","q"), excluded)

    def test_wide_unit(self):
        self.db.execute("INSERT INTO eligible VALUES('a','r','0')")
        for i in range(5000):
            add_links(self.db, pair_key("a",str(i)), ["shared"])
        close(self.db, 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM hidden").fetchone()[0],5000)
