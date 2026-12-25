import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from pilot.access import read
from pilot.access.test_access import fixture_cli


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(read, "_deny_access"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.script = self.root / "public" / "read.py"
        self.script.parent.mkdir()
        shutil.copyfile(read.__file__, self.script)
        self.index = self.script.with_name("index.json")
        self.rows = [
            {"id": "D02", "title": "  Straße [.*] ", "source": "AbC"},
            {"id": "D01", "title": "A B", "source": "abcD"},
        ]
        self.raw = json.dumps({"documents": self.rows}, indent=2).encode()
        self.index.write_bytes(self.raw)

    def invoke(self, *args):
        with patch.object(read, "__file__", str(self.script)):
            return fixture_cli("--search", *args)

    def test_exact_cli_and_relay(self):
        (self.root / "index.json").write_text("{}", encoding="utf-8")
        for query, expected in [
            ("d02", self.rows[:1]), ("STRASSE", self.rows[:1]),
            ("[.*]", self.rows[:1]), ("  ", self.rows[:1]),
            ("AbC", self.rows), ("BCD", self.rows[1:]), ("A B", self.rows[1:]),
            ("--help", []), ("D01A", []), ("$(echo x)", []),
        ]:
            with self.subTest(query=query):
                raw = json.dumps({"documents": expected}, ensure_ascii=False).encode() + b"\n"
                self.assertEqual(self.invoke(query), (0, raw, b""))
                self.assertEqual(read.search_output(self.raw, query), raw)
        self.assertEqual(self.invoke("A", "B"), self.invoke("A B"))
        self.assertEqual(self.index.read_bytes(), self.raw)
        self.assertEqual(set(self.script.parent.iterdir()), {self.script, self.index})

    def test_no_transport(self):
        with patch.object(read, "HTTPConnection", side_effect=AssertionError), \
                patch.object(read, "__file__", str(self.script)), \
                patch.object(sys, "argv", ["read.py", "--search", "D02"]), \
                patch.object(sys, "stdout") as stream:
            self.assertEqual(read.main(), 0)
            stream.buffer.write.assert_called_once_with(read.search_output(self.raw, "D02"))

    def test_bad_index_no_partial_output(self):
        self.index.unlink()
        for raw in (None, b"\xff", b"{", b"[]", b"{}", b'{"documents":{}}',
                    b"[" * 2000, self.raw.replace(b'"title":', b'"title":"x","title":'),
                    self.raw.replace(b'"source":', b'"extra":1,"source":'),
                    self.raw.replace(b'"abcD"', b'null')):
            if raw is not None:
                self.index.write_bytes(raw)
            self.assertEqual(self.invoke("D02"), (2, b"", b"Index unavailable\n"))

    def test_invalid_query(self):
        for args in ([], [""], ["a\nb"], ["a\rb"]):
            self.assertEqual(self.invoke(*args),
                             (1, b"", b"Usage: python /app/read.py --search QUERY\n"))
