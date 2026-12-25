"""Synthetic G2 source tuples only."""
from dataclasses import replace
import unittest

from pilot.creator.schema import Candidate, Edge, Provenance
from pilot.creator.g2.explanation._evidence import collect


def sample():
    candidate = Candidate("A", "test_role", "B", ("e1", "e2", "e3"), ("e4",), "test")
    rows = {}
    for i, (a, b) in enumerate((("A", "P"), ("P", "Q"), ("B", "Q"), ("A", "Q")), 1):
        key = "e" + str(i)
        edge = Edge(key, a, "role" + str(i), b, "2001-01-01", "2002-12-31",
                    "2001-02-03", ("u" + str(min(i, 3)),))
        pin = Provenance(str(min(i, 3)) * 64, f"/data/{key}")
        rows[key] = edge, pin, "publisher"
    return candidate, rows


class EvidenceTests(unittest.TestCase):
    def test_unique_lookup_order_and_reverse(self):
        c, rows = sample()
        facts, budget, cues = collect(c, {"contrary": ("e4",)}, "2002-12-31", rows.pop)
        self.assertFalse(rows)
        self.assertEqual(facts[2]["traversal"], ["Q", "B"])
        self.assertEqual(facts[2]["source"], "B")
        self.assertEqual(facts[2]["target"], "Q")
        self.assertEqual(facts[-1]["roles"], ["evidence", "contrary"])
        self.assertEqual(budget["units"], ["u1", "u2", "u3"])
        self.assertEqual(cues, dict(distinct_pins=3, distinct_families=1,
                                    shared_units=["u3"], outside_window=[]))

    def test_cited_budget(self):
        for n in (12, 13):
            c, rows = sample()
            edge, pin, family = rows["e4"]
            rows["e4"] = replace(edge, reads=tuple(f"u{i}" for i in range(1, n+1))), pin, family
            _, cost, _ = collect(c, {}, "2002-01-01", rows.__getitem__)
            self.assertEqual(cost["distinct"], n)
            self.assertEqual(cost["within_limit"], n <= 12)

    def test_dates_and_open_evidence(self):
        c, rows = sample()
        edge, pin, family = rows["e1"]
        rows["e1"] = replace(edge, end=None), pin, family
        with self.assertRaises(ValueError):
            collect(c, {}, "2002-01-01", rows.__getitem__)
        rows["e1"] = replace(edge, end=None), replace(pin, open_evidence="/valid"), family
        facts, _, cues = collect(c, {}, "2003-01-01", rows.__getitem__)
        self.assertEqual(facts[0]["open_evidence"], "/valid")
        self.assertEqual(cues["outside_window"], ["e2", "e3", "e4"])
        _, _, cues = collect(c, {}, "2001-02-02", rows.__getitem__)
        self.assertEqual(cues["outside_window"], list(rows))

    def test_corrupt_source(self):
        c, rows = sample()
        edge, pin, family = rows["e1"]
        for bad in (replace(pin, sha256="f"*63), replace(pin, locator=" ")):
            rows["e1"] = edge, bad, family
            with self.assertRaises(ValueError):
                collect(c, {}, "2002-01-01", rows.__getitem__)

    def test_invalid_paths(self):
        c, rows = sample()
        for path in ((), ("e2", "e1"), ("e1", "e1"), ("e1", "e2"), ("e1",)*9):
            with self.assertRaises(ValueError):
                collect(replace(c, path=path), {}, "2002-01-01", rows.__getitem__)

    def test_virtual_and_duplicated_evidence_refused_before_sql(self):
        c, _ = sample()
        for extra in (("e1",), ("@virtual",), ("e4",)*65):
            with self.assertRaises(ValueError):
                collect(replace(c, evidence=extra), {}, "2002-01-01", self.fail)
