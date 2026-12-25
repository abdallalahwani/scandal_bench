"""Inert synthetic inputs only."""

from dataclasses import replace
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from .probes import Endpoint, Pins, REVIEWS, compare_pair


def digest(raw):
    return sha256(raw).hexdigest()


class PairTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.probes.require_current", return_value=None))
        self.rows = [{"id": i, "title": "Item " + i, "source": "S"} for i in ("D01", "D02", "D03")]
        raw = self.index()
        base = {"D01": "é A B", "D02": "é C D", "D03": "é E F"}
        period = ("2001-01-01", "2001-12-31")
        self.pins = Pins(
            {"o": digest(b"raw")}, {i: digest(v.encode()) for i, v in base.items()},
            digest(raw), "D02", 4, b" ", b" -> ",
            (Endpoint("C", period, "ref1"), Endpoint("D", period, "ref2")),
            "->", period, ("2001-03-01", "2001-04-01"), ("D01", "D02"),
        )
        self.args = dict(control=base, linked={**base, "D02": "é C -> D"},
                         control_index=raw, linked_index=raw, originals={"o": b"raw"},
                         pins=self.pins, edge=("C", "->", "D"), equivalent_exists=False,
                         reviews={k: "ref/" + k for k in REVIEWS})

    def index(self):
        return json.dumps({"documents": self.rows}).encode()

    def probe(self, **changes):
        return compare_pair(**{**self.args, **changes})

    def reject(self, **changes):
        with self.assertRaises(ValueError):
            self.probe(**changes)

    def paired(self, raw):
        return self.probe(control_index=raw, linked_index=raw, pins=replace(self.pins, index=digest(raw)))

    def test_observations_never_clear_review(self):
        result = self.probe()
        self.assertEqual((result.position, result.control_bytes, result.linked_bytes), (2, 6, 9))
        self.assertIn("linked distinct body format", result.flags)
        self.assertIn("byte length changed", result.flags)
        self.assertIn("linked size extreme", result.flags)
        self.assertIn("entire corpus within budget", result.flags)
        self.assertEqual(result.pending_independent_checks, REVIEWS)

    def test_shared_shortcuts(self):
        self.rows[1]["source"] = "X:1"
        self.rows.reverse()
        self.rows.insert(0, self.rows.pop(1))
        flags = self.paired(self.index()).flags
        self.assertIn("index boundary", flags)
        self.assertIn("unique source", flags)
        self.assertIn("distinct source format", flags)
        self.rows[0]["title"] = "READ_FIRST"
        with self.assertRaisesRegex(ValueError, "cue"):
            self.paired(self.index())

    def test_index_drift_or_malformed(self):
        raw = self.index()
        self.reject(linked_index=raw + b" ")
        self.reject(control_index=raw + b" ", linked_index=raw + b" ")
        self.rows[0]["id"] = "D02"
        for bad in (self.index(), b"[]", b"\xff", raw.replace(b'"id":', b'"id":"z","id":'),
                    raw.replace(b'"source":', b'"extra":0,"source":')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.paired(bad)

    def test_pins_and_scope(self):
        self.reject(originals={})
        self.reject(originals={"o": b"RAW"})
        self.reject(control={**self.args["control"], "D01": "drift"})
        self.reject(linked=self.args["control"])
        for edits in ({"D02": "é D -> C"}, {"D03": "x"}, {"d": "x"}, {"D02": "é C -> D!"}):
            self.reject(linked={**self.args["linked"], **edits})
        for edits in (dict(before=b"x"), dict(offset=1), dict(offset=True), dict(after=b" "),
                      dict(document="z"), dict(control={}), dict(after=b"")):
            self.reject(pins=replace(self.pins, **edits))

    def test_evidence(self):
        for state in (True, None, 0):
            self.reject(equivalent_exists=state)
        self.reject(edge=("D", "->", "C"))
        self.reject(edge=("C", "=", "D"))
        left, right = self.pins.endpoints
        for endpoint in (left, replace(right, evidence=" "),
                         replace(right, valid=("2001-03-02", "2001-12-31"))):
            self.reject(pins=replace(self.pins, endpoints=(left, endpoint)))
        for interval in (("2000-12-31", "2001-03-02"), ("2001-03-01", "2001-02-28"),
                         ("2001-02-29", "2001-03-02")):
            self.reject(pins=replace(self.pins, effective=interval))
        for key in REVIEWS:
            refs = self.args["reviews"].copy()
            del refs[key]
            self.reject(reviews=refs)
            self.reject(reviews={**refs, key: " "})

    def test_path_distinct_limit(self):
        base = {**self.args["control"], **{f"D{i+10}": "x" for i in range(10)}}
        self.rows.extend({"id": f"D{i+10}", "title": "x", "source": "S"} for i in range(10))
        raw = self.index()
        pins = replace(self.pins, control={i: digest(v.encode()) for i, v in base.items()},
                       index=digest(raw))
        args = dict(control=base, linked={**base, **self.args["linked"]},
                    control_index=raw, linked_index=raw)
        ids = tuple(base)
        self.probe(**args, pins=replace(pins, sufficient_path=ids[:12] + ("D02",)))
        for path in (ids, ("D01",), ("D02", "missing")):
            self.reject(**args, pins=replace(pins, sufficient_path=path))

    def test_inaccessible(self):
        from .relay import check_id
        for key in ("a", "D1", "D11 ", "D０１", "D01\n"):
            with self.assertRaises(ValueError):
                check_id(key)
