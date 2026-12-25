"""Synthetic observation accounting tests only."""

import json
import unittest

from pilot.creator.g2.evaluation.funnel import summarize


def row(entity, **fields):
    return {"stage": "s", "category": "c", "scope": "p", "entity": entity, **fields}


class FunnelTests(unittest.TestCase):
    def test_stage_and_joint_groups(self):
        rows = [row("private-a"), row("private-a", scope=None),
                row("private-b", scope=None), row(None, category=None),
                row(None, exclusion="x"), row("private-c", exclusion="x"),
                row("private-a", stage="t", exclusion="y")]
        result = summarize(iter(rows))
        self.assertEqual(result, summarize(reversed(rows)))
        self.assertNotIn("private-", json.dumps(result, allow_nan=False))
        self.assertEqual(result["total_rows"], 7)
        first, second = result["stages"]
        self.assertEqual(first, {
            "stage": "s", "total": 6, "included": 4, "excluded": 2,
            "exclusions": {"x": 2}, "inclusion_share": 4/6,
            "missing_category": 1, "missing_scope": 2, "missing_entity": 2,
            "included_missing_entity": 1, "distinct_entities": 2,
            "concentration_denominator": 3, "top1_share": 2/3,
            "top5_share": 1, "hhi": 5/9,
        })
        self.assertEqual(second["exclusions"], {"y": 1})
        self.assertEqual(second["inclusion_share"], 0)
        groups = result["groups"]
        self.assertEqual(len(groups), 4)
        self.assertEqual(groups[1]["hhi"], 0.5)
        self.assertEqual(groups[2]["top1_share"], 1)
        self.assertEqual(sum(g["total"] for g in groups), 7)

    def test_top_five_with_ties(self):
        result = summarize(row(n) for n in [0, 0, 1, 2, 3, 4, 5, 6])
        stage = result["stages"][0]
        self.assertEqual(stage["top1_share"], 2/8)
        self.assertEqual(stage["top5_share"], 6/8)
        self.assertEqual(stage["hhi"], 10/64)

    def test_no_denominator(self):
        self.assertEqual(summarize([], max_rows=0, max_groups=0, max_entities=0),
                         {"total_rows": 0, "stages": [], "groups": []})
        for observation in (row(None), row(0, exclusion="x")):
            group = summarize([observation])["groups"][0]
            self.assertEqual(group["concentration_denominator"], 0)
            for metric in ("top1_share", "top5_share", "hhi"):
                self.assertIsNone(group[metric])

    def test_caps_and_single_pass(self):
        def stream():
            yield row(1)
            yield row(2, category="d", exclusion="x")
            self.fail("read past cap violation")

        for name in ("max_rows", "max_groups", "max_entities"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                summarize(stream(), **{name: 1})
            for invalid in (True, -1, 1.0):
                with self.assertRaises(ValueError):
                    summarize([], **{name: invalid})
        self.assertEqual(summarize([row(0), row(0)], max_rows=2, max_groups=1,
                                   max_entities=1)["total_rows"], 2)

    def test_invalid_observations(self):
        for invalid in (None, {}, row(True), row([]), row(""), row(2**256),
                        row(1, stage=None), row(1, scope=" "), row(1, category="a"*129),
                        row(1, exclusion=False), row(1, extra="x")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                summarize([invalid])
