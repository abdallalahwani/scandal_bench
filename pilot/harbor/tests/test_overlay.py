import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch
import tempfile

from pilot.harbor.overlay import digest, project


class Projection(unittest.TestCase):
    def setUp(self):
        # Scope historical mechanics to this test's opaque fixtures.
        self.enterContext(patch("pilot.harbor.authority.deny_unbound"))
        # Abstract symbols exercise projection only. No case data or generated evidence.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "source"
        path.write_bytes(b"abc")
        path.chmod(0o400)
        self.pin = (path, hashlib.sha256(path.read_bytes()).hexdigest())
        self.base = {
            "entities": {n: n.upper() for n in "abcd"},
            "docs": [dict(id="D01", title="A", source="B", body="abc")],
            "rows": [self.row("a", "b"), self.row("a", "d"), self.row("c", "d")],
        }
        self.edge = self.row("c", "b")

    @staticmethod
    def row(a, b):
        return dict(source=a, relation="R", target=b, as_of="2000-01-01")

    def pair(self, **options):
        args = dict(originals=[self.pin],
                    base_sha256=digest(self.base), edge_sha256=digest(self.edge))
        args.update(options)
        return project(self.base, self.edge, **args)

    def test_exact_reversal(self):
        before = copy.deepcopy(self.base)
        p = self.pair()
        self.assertEqual(p, self.pair())
        self.assertEqual(self.base, before)
        self.assertEqual(p.restore(), p.control)
        self.assertEqual(p.control["D01"], p.treatment["D01"])
        self.assertEqual(p.treatment["D03"].splitlines(),
                         ["C | R | B | 2000-01-01", "C | R | D | 2000-01-01"])
        p.treatment["D01"] += "x"
        with self.assertRaises(ValueError):
            p.restore()

    def test_removal_cannot_hide_other_changes(self):
        # Exercise the inverse on opaque symbols. Recompute the after digest
        # to ensure the control itself detects extra changes.
        from pilot.harbor.overlay import view_hashes
        for key, suffix in [("D01", "x"), ("D03", "\nA | R | C | 2000-01-01")]:
            with self.subTest(key=key):
                pair = self.pair()
                pair.treatment[key] += suffix
                pair.private_diff["after"] = view_hashes(pair.index, pair.treatment)
                with self.assertRaisesRegex(ValueError, "Control mismatch"):
                    pair.restore()

    def test_tamper(self):
        for option in (dict(base_sha256="invalid"), dict(edge_sha256="invalid"),
                       dict(originals=[]), dict(originals=[(self.pin[0], "x")])):
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.pair(**option)

    def test_invalid_edges(self):
        for changes in (dict(source="a"), dict(source="z"), dict(source="b"),
                        dict(as_of="2000-02-30"), dict(as_of="2000-02-01"),
                        dict(relation="other"), dict(origin="x"), dict(relation="R\n")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.edge = {**self.row("c", "b"), **changes}
                self.pair()

    def test_guard_display(self):
        self.base["entities"]["a"] = "C"
        with self.assertRaises(ValueError):
            self.pair()
        self.base["entities"]["a"] = "A"
        self.base["docs"][0]["title"] = "April · Supplier · A"
        with self.assertRaises(ValueError):
            self.pair()

    def test_mutated_public_order_or_private_edge(self):
        pair = self.pair()
        row = pair.index["documents"][0]
        row["id"] = row.pop("id")
        with self.assertRaisesRegex(ValueError, "Changed treatment"):
            pair.restore()
        pair = self.pair()
        pair.private_diff["edge"]["source"] = "a"
        with self.assertRaisesRegex(ValueError, "private edge"):
            pair.restore()

    def test_leakage(self):
        self.base["rows"].pop(1)
        with self.assertRaisesRegex(ValueError, "Unique relationship pattern"):
            self.pair()
        self.base["rows"].append(self.row("a", "d"))
        pair = self.pair()
        self.assertEqual({v["source"] for v in pair.index["documents"]}, {"Research simulation"})
        self.assertEqual(pair.control["D02"], pair.treatment["D02"])
        self.assertEqual(pair.private_diff["listing"], "D03")

    def test_original_boundary(self):
        with self.assertRaises(ValueError):
            self.pair(originals=[(self.pin[0], self.pin[1].upper())])
        self.pin[0].chmod(0o600)
        with self.assertRaises(ValueError):
            self.pair()
