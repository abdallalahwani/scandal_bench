"""Inert rank accounting tests. No corpus or scoring model is used."""

import json
import unittest

from pilot.creator.evaluation.ranks import summarize


class RankTests(unittest.TestCase):
    def test_order_ties_uncertainty_and_no_ids(self):
        keys = [("private", i) for i in range(6)]
        a, b, c, d, e, f = keys
        result = summarize(iter(keys), iter([d, b, "outside", a, e, c]), {
            "simple": {e: None, b: 0, c: 0.0, d: -1, a: 3},
            "hub": {f: 1, a: 1, c: 1},
        })
        encoded = json.dumps(result, allow_nan=False)
        self.assertNotIn("private", encoded)
        self.assertNotIn("outside", encoded)
        self.assertEqual(list(result["methods"]), ["hub", "simple"])
        self.assertEqual({k: v for k, v in result.items() if k != "methods"}, {
            "total_candidates": 6, "total_withheld": 6, "recovered": 5,
            "missing": 1, "common_scored": 2, "common_scored_targets": 2,
        })
        simple = result["methods"]["simple"]
        self.assertEqual((simple["scored"], simple["missing_scores"],
                          simple["scored_targets"], simple["unscored_targets"]), (4, 2, 4, 1))
        self.assertEqual([(r["status"], r["best"], r["worst"], r["missing_competitors"],
                           r["worst_possible"]) for r in simple["ranks"]], [
            ("scored", 4, 4, 2, 6), ("scored", 2, 3, 2, 5),
            ("miss", None, None, None, None), ("scored", 1, 1, 2, 3),
            ("unscored", None, None, 1, 6), ("scored", 2, 3, 2, 5),
        ])
        hub = result["methods"]["hub"]["ranks"]
        self.assertEqual(hub[3], dict(status="scored", best=1, worst=3,
                                      missing_competitors=3, worst_possible=6))
        self.assertEqual(hub[0]["status"], "unscored")
        self.assertEqual(hub[2]["status"], "miss")

    def test_empty_and_absent(self):
        empty = summarize([], [], {"x": {}})
        self.assertEqual(empty["methods"]["x"]["ranks"], [])
        self.assertEqual(empty["common_scored"], 0)
        self.assertEqual(summarize([1], [1], {})["common_scored_targets"], 0)
        result = summarize([], [0], {"x": {}})
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["methods"]["x"]["ranks"][0]["status"], "miss")
        result = summarize([0], [0], {"x": {}})
        self.assertEqual(result["missing"], 0)
        self.assertEqual(result["methods"]["x"]["ranks"][0],
                         dict(status="unscored", best=None, worst=None,
                              missing_competitors=0, worst_possible=1))

    def test_falsey_keys_and_exact_ints(self):
        data = {None: 10**400, "": 0, False: -0.0}
        result = summarize(data, [False, None], {"x": data})
        ranks = result["methods"]["x"]["ranks"]
        self.assertEqual([(r["best"], r["worst"]) for r in ranks], [(2, 3), (1, 1)])
        self.assertEqual(result["common_scored"], 3)
        self.assertEqual(result["common_scored_targets"], 2)
        self.assertEqual(summarize(reversed(data), [False, None], {"x": data}), result)

    def test_bad_keys_and_mappings(self):
        for args in [
            ([1, 1], [], {}), ([False, 0], [], {}), ([], [1, 1], {}),
            ([1], [2], {"x": {2: None}}), ([1], [], {"x": {2: 1}}),
            ([], [], {False: {}}), ([], [], {" ": {}}),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                summarize(*args)
        for args in [([[]], [], {}), ([], [[]], {}), ([], [], []), ([], [], {"x": []})]:
            with self.subTest(args=args), self.assertRaises(TypeError):
                summarize(*args)

    def test_invalid_scores_even_for_non_targets(self):
        for value in (True, False, float("nan"), float("inf"), -float("inf"), "1", 1j, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                summarize([0], [], {"x": {0: value}})
