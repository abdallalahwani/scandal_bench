"""Inert checks for one private JSON line."""

from copy import deepcopy
import unittest

from pilot.creator.explanation._stream import json_line


class JsonLineTests(unittest.TestCase):
    def test_exact_bytes_and_no_mutation(self):
        record = {
            "z": [None, True, False, 0, -1.5],
            "a": {"y": "é", "b": "\n\r\t\"\\\x00"},
        }
        before = deepcopy(record)
        expected = (
            '{"a":{"b":"\\n\\r\\t\\"\\\\\\u0000","y":"é"},'
            '"z":[null,true,false,0,-1.5]}\n'
        ).encode("utf-8")
        line = json_line(record)
        self.assertIsInstance(line, bytes)
        self.assertEqual(line, expected)
        self.assertEqual(json_line(record), line)
        self.assertEqual(record, before)
        self.assertEqual(list(record), ["z", "a"])
        self.assertEqual(list(record["a"]), ["y", "b"])

    def test_limit_counts_utf8_and_final_lf(self):
        record = {"x": "é"}
        expected = b'{"x":"\xc3\xa9"}\n'
        self.assertEqual(json_line(record, max_bytes=len(expected)), expected)
        with self.assertRaises(ValueError):
            json_line(record, max_bytes=len(expected) - 1)
        self.assertEqual(record, {"x": "é"})
        self.assertEqual(json_line({}, max_bytes=3), b"{}\n")

    def test_default_limit(self):
        size = 65536 - len(b'{"x":""}\n')
        self.assertEqual(len(json_line({"x": "A" * size})), 65536)
        with self.assertRaises(ValueError):
            json_line({"x": "A" * (size + 1)})

    def test_invalid_limits(self):
        for limit in (0, -1, False, True, None, 10.0, "10"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                json_line({}, max_bytes=limit)

    def test_nonfinite_numbers(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                json_line({"x": [{"y": value}]})

    def test_invalid_text_in_keys_and_values(self):
        for text in ("\ud800", "x\udfff", "\ud800\udc00"):
            for record in ({"x": [text]}, {"x": {text: "A"}}):
                with self.subTest(record=record), self.assertRaises(ValueError):
                    json_line(record)

    def test_non_string_keys(self):
        for key in (0, True, None, 1.5, b"A", ("A",)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                json_line({"x": [{key: "B"}]})

    def test_unsupported_values(self):
        for value in (b"\xff", ("A",), {"A"}, object()):
            record = {"x": [value]}
            with self.subTest(value=value), self.assertRaises(ValueError):
                json_line(record)
            self.assertIs(record["x"][0], value)

    def test_requires_object_at_root(self):
        for record in (None, True, 1, "A", [], [{}]):
            with self.subTest(record=record), self.assertRaises(ValueError):
                json_line(record)


if __name__ == "__main__":
    unittest.main()
