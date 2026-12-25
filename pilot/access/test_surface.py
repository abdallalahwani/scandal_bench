"""Inert checks for the host's paired inventory comparison. No service or case."""
import hashlib
import json
from pathlib import Path
import unittest

from pilot.access import audit, read


def files(rows):
    return {"index.json": json.dumps({"documents": rows}, indent=2).encode(),
            "read.py": Path(read.__file__).read_bytes()}


def pins(surface):
    return {name: hashlib.sha256(raw).hexdigest() for name, raw in surface.items()}


class SurfaceTests(unittest.TestCase):
    def setUp(self):
        self.row = {"id": "D02", "title": "Å", "source": "B"}
        self.original = files([self.row])
        self.expected = pins(self.original)

    def test_byte_match(self):
        audit.check_surface(self.original, self.original.copy(), self.expected)

    def test_identical_leaks_and_one_sided_drift(self):
        for changed in (
            {**self.original, "report.md": b""},
            {**self.original, "state.json": b"{}"},
            {"index.json": self.original["index.json"]},
            {**self.original, "read.py": self.original["read.py"] + b"# X"},
            files([dict(self.row, title="A (3)")]),
            files([dict(self.row, source="B/control")]),
        ):
            for left, right in ((changed, changed), (self.original, changed),
                                (changed, self.original)):
                with self.assertRaises(ValueError):
                    audit.check_surface(left, right, self.expected)

    def test_schema_even_if_pin_matches(self):
        for rows in ([], [self.row, self.row], [dict(self.row, id="D2")],
                     [dict(self.row, body="X")], [dict(self.row, size="1")],
                     [dict(self.row, title="A\u202eB")], [dict(self.row, source=" ")],
                     [dict(self.row, title="A\nB")]):
            view = files(rows)
            with self.assertRaises(ValueError):
                audit.check_surface(view, view.copy(), pins(view))
        view = {**self.original, "index.json": self.original["index.json"] + b" "}
        with self.assertRaises(ValueError):
            audit.check_surface(view, view.copy(), pins(view))

    def test_missing_pins(self):
        for bad in (None, {}, {**self.expected, "read.py": True}):
            with self.assertRaises(ValueError):
                audit.check_surface(self.original, self.original.copy(), bad)
