import unittest
from itertools import product

from scandalgen.verify import prove


# Fictional stock counts. The two warehouse lines independently fix the same count.
BALANCE = 10
SPEC = {
    "ranges": dict.fromkeys(("warehouse", "shop", "depot"), (0, 10000)),
    "rows": [
        ("Warehouse", "On site", {"warehouse": 1}, 1),
        ("Warehouse", "Off site", {"balance": 1, "warehouse": -1}, 1),
        ("Shop", "On site", {"shop": 1}, 1),
        ("Depot", "On site", {"depot": 1}, 1),
    ],
    "claim": ("Summary", "Total stock", {"warehouse": 1, "shop": 1, "depot": 1}, 2),
}
OBSERVED = (2, 8, 3, 4, 8)


def possible_totals(values):
    return {
        w + s + d
        for w, s, d in product(range(BALANCE + 1), repeat=3)
        if w + s + d <= BALANCE
        and all(
            seen is None or seen == actual
            for seen, actual in zip(values[:-1], (w, BALANCE - w, s, d), strict=True)
        )
    }


class ScheduleOmissionTests(unittest.TestCase):
    def test_each_schedule_is_required(self):
        claim = OBSERVED[-1]
        self.assertEqual(possible_totals(OBSERVED), {9})
        self.assertNotEqual(claim, 9)
        self.assertEqual(prove(SPEC, OBSERVED, BALANCE), "misstatement")

        titles = [row[0] for row in SPEC["rows"]]
        for title in sorted(set(titles)):
            with self.subTest(skip=title):
                masked = tuple(
                    None if t == title else v for t, v in zip(titles, OBSERVED[:-1], strict=True)
                ) + (claim,)
                totals = possible_totals(masked)
                self.assertIn(claim, totals)
                self.assertTrue(totals - {claim})
                self.assertEqual(prove(SPEC, masked, BALANCE), "insufficient")
                self.assertEqual(prove(SPEC, OBSERVED, BALANCE, skip=title), "insufficient")

                # Dropping another schedule would make this lower claim possible.
                lower = OBSERVED[:-1] + (min(totals) - 1,)
                self.assertEqual(prove(SPEC, lower, BALANCE, skip=title), "misstatement")
