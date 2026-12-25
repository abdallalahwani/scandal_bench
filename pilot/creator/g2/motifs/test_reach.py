import unittest

from .reach import Bounds, Incomplete, ancestors, contrast


class Traversal(unittest.TestCase):
    def setUp(self):
        self.g = {"s": (("p", "ps"),), "p": (("c", "cp"),)}
        self.lookup = lambda n: self.g.get(n, ())

    def run_case(self, **kwargs):
        return contrast("s", "t", "c", "t", self.lookup, **kwargs)

    def test_restore(self):
        r = self.run_case()
        self.assertEqual(r["removed"], r["before"])
        self.assertEqual(r["after"]["paths"], ((("ps","cp"), ("@virtual",)),))
        self.assertNotIn("t",self.g)

    def test_equivalent(self):
        self.g.update(t=(("z","zt"),), z=(("c","cz"),))
        with self.assertRaisesRegex(Incomplete, "prior_common_control"):
            self.run_case()

    def test_cycle_outside_shortest(self):
        self.g.update(s=(("p","ps"),("c","cs")), c=(("p","pc"),))
        with self.assertRaisesRegex(Incomplete, "control_cycle"):
            self.run_case()

    def test_cycle_overlay(self):
        self.g["c"]=(("t","tc"),)
        with self.assertRaisesRegex(Incomplete, "control_cycle"):
            self.run_case()

    def test_wrong_direction(self):
        with self.assertRaisesRegex(Incomplete, "wrong_orientation"):
            contrast("t", "s", "c", "s", self.lookup)

    def test_raw_and_topological_limits(self):
        self.g["p"] *= 3
        self.run_case(bounds=Bounds(3,2,4))
        for limit in (Bounds(2,2,4),Bounds(3,1,4),Bounds(3,2,3)):
            with self.assertRaises(Incomplete):
                self.run_case(bounds=limit)
        with self.assertRaises(ValueError):
            Bounds(depth=0)

    def test_change_during_recheck(self):
        def changing(n):
            if n=="t":
                self.g["s"]=(("p","different"),)
            return self.lookup(n)
        with self.assertRaisesRegex(Incomplete,"unstable_restoration"):
            contrast("s","t","c","t",changing)

    def test_multiroute(self):
        self.g.update(s=(("c","cs"),("p","ps")))
        self.assertEqual(ancestors("s",self.lookup)["c"], ("cs",))
        with self.assertRaisesRegex(Incomplete,"control_depth"):
            self.run_case(bounds=Bounds(depth=1))

    def test_full_bounded_chain(self):
        chain = {str(i): ((str(i+1), str(i)),) for i in range(127)}
        visited = []
        def parents(n):
            visited.append(n)
            return chain.get(n, ())
        self.assertEqual(ancestors("0", parents)["127"], tuple(map(str, range(127))))
        self.assertEqual(visited, list(map(str, range(128))))
        chain["127"] = (("128", "overflow"),)
        with self.assertRaisesRegex(Incomplete, "control_nodes"):
            ancestors("0", parents)
        chain["127"] = (("90", "cycle"),)
        with self.assertRaisesRegex(Incomplete, "control_cycle"):
            ancestors("0", parents, bounds=Bounds(depth=8))

    def test_deep_prior_or_overlay_cycle(self):
        self.g["c"] = (("0", "start"),)
        self.g.update({str(i): ((str(i+1), str(i)),) for i in range(12)})
        self.g["t"] = (("12", "shared"),)
        with self.assertRaisesRegex(Incomplete, "prior_common_control"):
            self.run_case()
        del self.g["t"]
        self.g["12"] = (("t", "back"),)
        with self.assertRaisesRegex(Incomplete, "control_cycle"):
            self.run_case()
