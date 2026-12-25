"""Synthetic tests for reversible quoting and bounded plain text."""

import json
import unittest

from pilot.creator.g2.explanation._text import bounded, quote


class QuoteTests(unittest.TestCase):
    def test_readable_unicode_and_json_round_trip(self):
        for value in ("", "é 漢字 🟢", 'A"B\\C', "e\u0301"):
            with self.subTest(value=value):
                literal = quote(value)
                self.assertIsInstance(literal, str)
                self.assertEqual(literal, json.dumps(value, ensure_ascii=False))
                self.assertEqual(json.loads(literal), value)

    def test_controls_separators_and_bidi_are_escaped(self):
        controls = "".join(map(chr, range(32))) + "\x7f\x85\u2028\u2029\u202e"
        for char in controls:
            with self.subTest(codepoint=ord(char)):
                value = "A" + char + "B"
                literal = quote(value)
                self.assertNotIn(char, literal)
                self.assertEqual(json.loads(literal), value)

    def test_invalid_values(self):
        for value in (None, True, 1, b"A", [], {}, "A\ud800", "\udfffB"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                quote(value)


class BoundedTests(unittest.TestCase):
    def test_empty_and_blank_lines(self):
        self.assertEqual(bounded(iter(())), "")
        self.assertEqual(bounded([""], max_bytes=1), "\n")
        self.assertEqual(bounded(iter([" A ", "", "B"])), " A \n\nB\n")

    def test_utf8_budget_includes_each_lf(self):
        lines = ["é", "漢"]
        self.assertEqual(bounded(lines, max_bytes=7), "é\n漢\n")
        with self.assertRaises(ValueError):
            bounded(lines, max_bytes=6)

    def test_default_limit(self):
        exact = "A" * 262143
        self.assertEqual(bounded([exact]), exact + "\n")
        with self.assertRaises(ValueError):
            bounded([exact + "A"])

    def test_overflow_stops_immediately(self):
        def lines():
            yield "A"
            yield "BC"
            self.fail("Consumed another line after overflow")

        with self.assertRaises(ValueError):
            bounded(lines(), max_bytes=4)

    def test_invalid_lines(self):
        for line in ("A\rB", "A\nB", "A\r\n", "\n", None, 1, b"A", "\ud800"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                bounded(["A", line])

    def test_invalid_limit_even_for_empty_input(self):
        for limit in (False, True, 0, -1, 2.0, None, "2", b"2"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                bounded([], max_bytes=limit)


if __name__ == "__main__":
    unittest.main()
