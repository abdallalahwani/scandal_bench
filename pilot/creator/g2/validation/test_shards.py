"""Synthetic partition receipts only."""

from hashlib import sha256
import tracemalloc
import unittest

from pilot.creator.g2.validation.shards import verify_shards


EMPTY = sha256(b"").hexdigest()
INPUT = sha256(b"abc").hexdigest()
OUTPUT = sha256(b"ab").hexdigest()
EXPECTED = (("a", 3, INPUT), ("b", 0, EMPTY), ("c", 2, OUTPUT))
ACTUAL = (("a", 3, 2, 1, 0, INPUT), ("b", 0, 0, 0, 0, EMPTY),
          ("c", 2, 0, 2, 0, OUTPUT))


class ShardTests(unittest.TestCase):
    def test_empty_and_excluded_partitions(self):
        self.assertEqual(verify_shards(iter(EXPECTED), iter(ACTUAL)),
                         dict(partitions=3, examined=5, retained=2, excluded=3))
        self.assertEqual(verify_shards((), ()),
                         dict(partitions=0, examined=0, retained=0, excluded=0))

    def test_coverage_order_and_duplicates(self):
        for indices in ((0, 2), (0, 1), (1, 2), (0, 1, 1, 2), (1, 0, 2)):
            left = tuple(EXPECTED[i] for i in indices)
            right = tuple(ACTUAL[i] for i in indices)
            cases = [(EXPECTED, right), (left, ACTUAL)]
            if len(indices) >= 3:
                cases.append((left, right))
            for expected, actual in cases:
                with self.subTest(expected=expected, actual=actual), self.assertRaises(ValueError):
                    verify_shards(expected, actual)

    def test_accounting_and_input_domain(self):
        for row in (("a", 3, 2, 1, 0, OUTPUT), ("A", 3, 2, 1, 0, INPUT),
                    ("a", 2, 2, 0, 0, INPUT), ("a", 3, 2, 1, 1, INPUT),
                    ("a", 3, 2, 0, 1, INPUT), ("a", 3, 2, 0, 0, INPUT),
                    ("a", 3, 3, 1, 0, INPUT), ("a", 3, 4, -1, 0, INPUT)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                verify_shards(EXPECTED[:1], [row])

    def test_strict_counts(self):
        for side, width in ((0, 1), (1, 4)):
            for index in range(1, width + 1):
                for bad in (False, 0.0, "0", None, -1):
                    pair = [[EXPECTED[1]], [ACTUAL[1]]]
                    row = pair[side][0]
                    pair[side][0] = row[:index] + (bad,) + row[index + 1:]
                    with self.subTest(side=side, index=index, bad=bad), self.assertRaises(ValueError):
                        verify_shards(*pair)

    def test_malformed_rows_and_streams(self):
        for key, digest in ((None, INPUT), ("", INPUT), (" ", INPUT), ("a", INPUT.upper()),
                            ("a", INPUT[:-1]), ("a", "g"*64), ("a", INPUT.encode())):
            with self.subTest(key=key, digest=digest), self.assertRaises(ValueError):
                verify_shards([(key, 3, digest)], [(key, 3, 2, 1, 0, digest)])
        for left, right in ((None, ()), ((), 1), ("", ()), ([None], ACTUAL[:1]),
                            ([list(EXPECTED[0])], ACTUAL[:1]), (EXPECTED[:1], [("a",)])):
            with self.subTest(left=left, right=right), self.assertRaises(ValueError):
                verify_shards(left, right)

    def test_streaming(self):
        # Lockstep detects eager reads. Wide unique keys expose retained history.
        seen = [0, 0]
        def stream(side):
            for i in range(4096):
                seen[side] += 1
                self.assertLessEqual(abs(seen[0] - seen[1]), 1)
                key = f"{i:04d}" + "x" * 1024
                yield (key, 1, INPUT) if not side else (key, 1, 1, 0, 0, INPUT)

        owned = not tracemalloc.is_tracing()
        if owned:
            tracemalloc.start()
        try:
            totals = verify_shards(stream(0), stream(1))
            if owned:
                self.assertLess(tracemalloc.get_traced_memory()[1], 1024 * 1024)
        finally:
            if owned:
                tracemalloc.stop()
        self.assertEqual(totals, dict(partitions=4096, examined=4096, retained=4096, excluded=0))
