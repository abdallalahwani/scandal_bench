"""A shortcut success is a warning even when candidate recovery is perfect."""
import json
import unittest

from pilot.creator.validation.test_isolation import inert


class BlindRanks(unittest.TestCase):
    def test_class_only_shortcut_and_ties(self):
        with inert():
            from pilot.creator.evaluation.ranks import summarize
            # Only one commercial label amid public institutions. The second
            # fixture adds a genuine class peer in this synthetic population.
            for kinds, width in (("PPPC", 1), ("PPCC", 2)):
                names = ["opaque_" + str(i) for i in range(4)]
                scores = {"class": {k: int(v == "C") for k, v in zip(names, kinds)},
                          "graph": dict.fromkeys(names, 1)}
                for order in (names, names[::-1]):
                    result = summarize(order, [names[-1]], scores)
                    self.assertNotIn("opaque_", json.dumps(result))
                    self.assertEqual(result["recovered"], 1)
                    for key, last in (("class", width), ("graph", 4)):
                        rank = result["methods"][key]["ranks"][0]
                        self.assertEqual((rank["best"], rank["worst"]), (1, last))

    def test_missing_is_neither_low_score_nor_negative(self):
        with inert():
            from pilot.creator.evaluation.ranks import summarize
            scores = {"x": {"a": 0, "b": None, "c": 0, "d": 1},
                      "y": {"b": 0, "d": 1}}
            out = summarize("abcd", "abz", scores)
            self.assertEqual([out[k] for k in ("total_candidates", "total_withheld",
                             "recovered", "missing", "common_scored", "common_scored_targets")],
                             [4, 3, 2, 1, 1, 0])
            ranks = out["methods"]["x"]["ranks"]
            self.assertEqual([r["status"] for r in ranks], ["scored", "unscored", "miss"])
            self.assertEqual([ranks[0][k] for k in ("best", "worst", "worst_possible")],
                             [2, 3, 4])
            for bad in ({"x": {"z": 1}}, {"x": {"a": float("nan")}}):
                with self.assertRaises(ValueError):
                    summarize("abcd", "abz", bad)
