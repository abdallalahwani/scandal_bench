"""Synthetic arithmetic and wire-format checks for G2 controls."""
from fractions import Fraction
from hashlib import sha256
import unittest

from . import _numeric as numeric


class NumericTests(unittest.TestCase):
    def test_reordered_equal_totals(self):
        for degrees in ([3] * 3, [2] * 2, [3, 2, 3, 2, 3], [2, 2, 3, 3, 3]):
            with self.subTest(degrees=degrees):
                exact = sum(Fraction(1, d) for d in degrees)
                accumulated = sum(numeric.weight((d,)) for d in degrees)
                self.assertIsInstance(accumulated, Fraction)
                self.assertEqual(accumulated, exact)

    def test_tiny_weights(self):
        for a, b in ((10**18 + 3, 10**18 + 7), (10**22, 10**23 + 1), (6, 10**400)):
            with self.subTest(a=a, b=b):
                weight = numeric.weight((a, b))
                self.assertIsInstance(weight, Fraction)
                self.assertEqual(weight, Fraction(1, a) * Fraction(1, b))

    def test_bad_degrees(self):
        for degrees in ((), (1,), (2, 0), (-2,), (True,), (2.0,), ("3",), (2, None)):
            with self.subTest(degrees=degrees), self.assertRaises(ValueError):
                numeric.weight(degrees)

    def test_hex_round_trip_beyond_decimal_digit_limit(self):
        huge = Fraction(2**20000 + 1, 2**20000)
        for value in (Fraction(0), Fraction(1, 3), huge, 1 / huge):
            encoded = numeric.encode(value)
            self.assertIsInstance(encoded, str)
            self.assertEqual(encoded, f"{value.numerator:x}/{value.denominator:x}")
            decoded = numeric.decode(encoded)
            self.assertIsInstance(decoded, Fraction)
            self.assertEqual(decoded, value)

    def test_exact_third_matches_peer_mean(self):
        twice_others = 2 * (Fraction(1, 2) + Fraction(1, 6))
        baseline, margin = numeric.contrast(Fraction(1, 3), twice_others, 2)
        self.assertIsInstance(baseline, float)
        self.assertIsInstance(margin, float)
        self.assertEqual((baseline, margin), (1 / 3, 0.0))

    def test_dyads_have_equal_weight(self):
        # One peer dyad has both directions. The other has just one.
        first = (Fraction(1, 2) + Fraction(1, 4)) / 2
        second = Fraction(1, 5)
        mean = (first + second) / 2
        twice_others = Fraction(1, 2) + Fraction(1, 4) + 2 * second
        self.assertEqual(numeric.contrast(Fraction(1, 4), twice_others, 2),
                         (float(mean), float(Fraction(1, 4) - mean)))

    def test_huge_totals_retain_small_signed_margins(self):
        count = 10**12 + 7
        for value in (Fraction(1, 3), Fraction(10**30)):
            for sign in (-1, 1):
                with self.subTest(value=value, sign=sign):
                    delta = Fraction(sign, 10**90)
                    mean = value + delta
                    self.assertEqual(float(value), float(mean))
                    self.assertEqual(numeric.contrast(value, 2 * count * mean, count),
                                     (float(mean), float(-delta)))

    def test_no_peers(self):
        self.assertEqual(numeric.contrast(Fraction(1), Fraction(0), 0), (None, None))

    def test_seeded_ascii_priority(self):
        for seed in (0, 19, 2**64 - 1):
            fields = [seed, "é", "r", "🚀"]
            raw = b"[" + str(seed).encode("ascii") + br',"\u00e9","r","\ud83d\ude80"]'
            self.assertEqual(numeric.wire(fields).encode("ascii"), raw)
            expected = int(sha256(raw).hexdigest()[:12], 16)
            self.assertEqual(numeric.priority(*fields), expected)
            self.assertEqual(numeric.priority(*fields), expected)

    def test_invalid_seed(self):
        for seed in (-1, True, 1.0, 2**64):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                numeric.priority(seed, "a", "r", "b")
