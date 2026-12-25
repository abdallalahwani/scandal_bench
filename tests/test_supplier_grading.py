import unittest
from copy import deepcopy

from investigation.grading import grade


class SupplierGradingTests(unittest.TestCase):
    def setUp(self):
        self.answer = dict(
            verdict="omitted",
            supplier="Sim Café-Rook 07 Ltd",
            amount=735,
            evidence=["SIM-a", "SIM-é"],
        )
        self.truth = dict(deepcopy(self.answer), explanation="Fictional host note")
        self.seen = {"SIM-a", "SIM-é", "SIM-extra"}

    def assert_grade(self, answer, *failed):
        result = grade(self.truth, self.seen, answer)
        names = ("schema", "verdict", "supplier", "amount", "evidence")
        self.assertEqual(result, {
            "passed": not failed,
            "checks": {name: name not in failed for name in names},
        })
        self.assertIs(type(result["passed"]), bool)
        for flag in result["checks"].values():
            self.assertIs(type(flag), bool)

    def test_resolved_verdicts_keep_total_paid(self):
        for verdict in ("omitted", "clear", "insufficient"):
            with self.subTest(verdict=verdict):
                self.truth["verdict"] = verdict
                answer = dict(self.answer, verdict=verdict)
                self.assert_grade(answer)
                self.assert_grade(dict(answer, amount=0), "amount")
                wrong = "clear" if verdict == "omitted" else "omitted"
                self.assert_grade(dict(answer, verdict=wrong), "verdict")

    def test_exact_verdict_vocabulary(self):
        for value in ("OMITTED", "omitted ", "other", [], None):
            with self.subTest(value=value):
                self.assert_grade(dict(self.answer, verdict=value), "schema", "verdict")

    def test_supplier_canonical_equivalence(self):
        name = " \tsIM\u00a0 CAFE\u0301-ROOK\n07  LTD "
        self.assert_grade(dict(self.answer, supplier=name))

    def test_distinct_suppliers(self):
        for name in (
            "Sim Cafe-Rook 07 Ltd",
            "Sim Café Rook 07 Ltd",
            "Sim Café-Rook 07",
            "Sim Café-Rook 7 Ltd",
            "Sim Café-Rook ０７ Ltd",
            "SimCafé-Rook 07 Ltd",
            "Sim Café-Rook 07 Limited",
        ):
            with self.subTest(name=name):
                self.assert_grade(dict(self.answer, supplier=name), "supplier")

    def test_casefold_collisions_are_distinct(self):
        for left, right in (
            ("Moss", "Moß"), ("Office", "Oﬃce"), ("Sage", "ſage"),
            ("μ", "µ"), ("Maße", "Masse"),
        ):
            for actual, submitted in ((left, right), (right, left)):
                with self.subTest(actual=actual, submitted=submitted):
                    self.truth["supplier"] = f"Sim {actual} Ltd"
                    answer = dict(self.answer, supplier=f"Sim {submitted} Ltd")
                    self.assert_grade(answer, "supplier")

    def test_amount_requires_exact_integer(self):
        self.truth["amount"] = 1
        self.assert_grade(dict(self.answer, amount=1))
        for value in (True, False, 1.0, "1", None, {}, []):
            with self.subTest(value=value):
                self.assert_grade(dict(self.answer, amount=value), "schema", "amount")

    def test_reordered_with_extra_reads_and_no_mutation(self):
        self.answer["evidence"].reverse()
        inputs = (self.truth, self.seen, self.answer)
        before = deepcopy(inputs)
        self.assert_grade(self.answer)
        self.assertEqual(inputs, before)

    def test_required_but_unread(self):
        self.seen.remove("SIM-a")
        self.assert_grade(self.answer, "evidence")

    def test_unique_exact_opaque_ids(self):
        ids = self.answer["evidence"]
        self.seen.update({"sim-a", "SIM-a ", "SIM-e\u0301"})
        for refs in (
            [], ids[:-1], ids + ids[:1], ids + ["SIM-extra"],
            ["sim-a", ids[1]], ["SIM-a ", ids[1]], [ids[0], "SIM-e\u0301"],
        ):
            with self.subTest(refs=refs):
                self.assert_grade(dict(self.answer, evidence=refs), "evidence")

    def test_bad_evidence_types(self):
        ids = self.answer["evidence"]
        for refs in (None, ids[0], tuple(ids), set(ids), {}, [1], [None], [{}], ids + [[]]):
            with self.subTest(refs=refs):
                self.assert_grade(dict(self.answer, evidence=refs), "schema", "evidence")

    def test_exact_keys(self):
        self.assert_grade(dict(self.answer, extra=None), "schema")
        self.assert_grade(self.truth, "schema")
        for key in self.answer:
            answer = self.answer.copy()
            del answer[key]
            self.assert_grade(answer, "schema", key)

    def test_non_objects(self):
        for answer in (None, 0, "answer", [], [self.answer]):
            self.assert_grade(answer, "schema", "verdict", "supplier", "amount", "evidence")

    def test_reject_str_subclasses_before_comparison_or_hashing(self):
        class Trap(str):
            def __hash__(self):
                raise AssertionError("unexpected hash")

            def __eq__(self, other):
                raise AssertionError("unexpected comparison")

        for field in ("supplier", "verdict"):
            self.assert_grade(dict(self.answer, **{field: Trap(self.answer[field])}), "schema", field)
        refs = [Trap(item) for item in self.answer["evidence"]]
        self.assert_grade(dict(self.answer, evidence=refs), "schema", "evidence")
