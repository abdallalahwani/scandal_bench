import unittest

from pilot.creator.g2.evaluation.comparison import comparison


class TestComparison(unittest.TestCase):
    def setUp(self):
        self.keys = [(x, "role", x+"2") for x in "abcd"]
        self.pool = dict.fromkeys(self.keys, ("x", "y", 3, 4))
        self.scores = {k: {"simple": 0, "graph": i} for i, k in enumerate(self.keys)}
        self.exclude = {("a", "a2")}

    def check_result(self, complete=True):
        return comparison(self.pool, self.scores, self.keys[:1], self.exclude,
                          methods=("simple", "graph"), complete=complete)

    def test_ties_and_collateral(self):
        self.exclude.add(("d", "d2"))
        r = self.check_result()
        self.assertTrue(r["performance_available"])
        target = r["details"][0]
        self.assertEqual(target["overall"]["simple"]["worst"], 4)
        self.assertEqual(target["paired"]["simple"]["best"], 1)
        self.assertEqual(target["paired"]["graph"]["best"], 3)
        self.exclude.update({("b", "b2"), ("c", "c2")})
        other = self.check_result()
        self.assertFalse(other["performance_available"])
        self.assertEqual(target["overall"], other["details"][0]["overall"])

    def test_common_support(self):
        for k in self.keys[1:]:
            self.scores[k]["graph"] = None
        r = self.check_result()
        self.assertFalse(r["performance_available"])
        self.assertEqual(r["details"][0]["overall"]["graph"]["worst_possible"], 4)
        self.assertEqual(r["common_scored"], 1)
        self.assertEqual(r["paired_targets"], 1)

    def test_truncation_miss_and_pool_mismatch(self):
        self.assertEqual(self.check_result(False)["status"], "truncated")
        self.pool.pop(self.keys[0])
        with self.assertRaises(ValueError):
            self.check_result()
        self.scores.pop(self.keys[0])
        r = self.check_result()
        self.assertEqual(r["generation_misses"], 1)
        self.assertFalse(r["performance_available"])

    def test_singleton_and_nonfinite(self):
        self.pool = {self.keys[0]: None}
        self.scores = {self.keys[0]: self.scores[self.keys[0]]}
        self.assertFalse(self.check_result()["performance_available"])
        for bad in (float("nan"), float("inf"), True):
            self.scores[self.keys[0]]["graph"] = bad
            with self.assertRaises(ValueError):
                self.check_result()

    def test_exact_bound(self):
        from pilot.creator.g2.evaluation.comparison import MAX_POOL
        pool = {(str(i),"role","t"):None for i in range(MAX_POOL)}
        scores = dict.fromkeys(pool,{"simple":0})
        r = comparison(pool,scores,[],set(),methods=("simple",),complete=True)
        self.assertEqual(r["generated"],100000)
        pool["over","role","t"] = None
        with self.assertRaisesRegex(ValueError,"comparison limit"):
            comparison(pool,scores,[],set(),methods=("simple",),complete=True)

    def test_complete_empty_separate_from_collapse(self):
        args = ({}, {}, self.keys[:3], {k[::2] for k in self.keys})
        for complete,shared,status in ((True,False,"empty_pool"),
                                       (True,True,"infeasible_shared_source"),
                                       (False,True,"truncated")):
            r = comparison(*args,methods=("simple",),complete=complete,shared_source=shared)
            self.assertEqual(r["status"],status)
            self.assertFalse(r["performance_available"])
            if status=="empty_pool":
                self.assertEqual((r["recovered"],r["generation_misses"]),(0,3))
                self.assertEqual(len(r["details"]),3)
            else:
                self.assertNotIn("generation_misses",r)
