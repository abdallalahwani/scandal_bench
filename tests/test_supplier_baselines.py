"""Exercise the public solver interface and the two supplier baselines."""

import unittest
from uuid import NAMESPACE_URL, uuid5

from investigation.baselines import negative_control, run


class SolverInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.documents = [
            {"id": f"D{i:02}", "title": f"Record {i}", "source": "Archive", "body": str(i)}
            for i in range(13)
        ]

    def test_only_public_fields_reach_solver(self):
        public = self.documents[0]
        private = dict(public, truth="secret", variant="hidden", role="target", seed=42)

        def solver(brief, directory, read):
            self.assertEqual(brief, "Investigate")
            self.assertEqual(directory, [{"id": "D00", "title": "Record 0", "source": "Archive"}])
            self.assertEqual(read("D00"), dict(public, remaining=11))
            return {"evidence": ["D00"]}

        answer, seen = run("Investigate", [private], solver)
        self.assertEqual(answer, {"evidence": ["D00"]})
        self.assertEqual(seen, {"D00"})

    def test_limit_counts_only_distinct_successful_reads(self):
        def solver(brief, directory, read):
            with self.assertRaises(KeyError):
                read("missing")
            for i in range(12):
                self.assertEqual(read(f"D{i:02}")["remaining"], 11 - i)
            self.assertEqual(read("D00"), dict(self.documents[0], remaining=0))
            with self.assertRaises(RuntimeError):
                read("D12")
            self.assertEqual(read("D11")["remaining"], 0)

        _, seen = run("Investigate", self.documents, solver)
        self.assertEqual(seen, {f"D{i:02}" for i in range(12)})

    def test_runs_have_independent_budgets_and_seen_sets(self):
        def first(brief, directory, read):
            for doc in directory[:12]:
                read(doc["id"])

        _, earlier = run("Investigate", self.documents, first)
        record, later = run("Investigate", self.documents, lambda b, d, read: read("D12"))
        self.assertEqual(record["remaining"], 11)
        self.assertEqual(later, {"D12"})
        self.assertEqual(len(earlier), 12)


class SupplierBaselineTests(unittest.TestCase):
    def test_transfer_effective_on_settlement_day(self):
        from investigation.baselines import reference

        bodies = {
            "Settled payments | H1 2025": "2025-03-08 | V137 | GBP 25\n2025-03-09 | V924 | GBP 40",
            "Settled payments | H2 2025": "2025-09-01 | V137 | GBP 25",
            "Supplier directory | 2025": "V137 | Example Ltd | R1234\nV924 | Other Ltd | R5678",
            "Buyer control history | 2025": "From 2020-01-01 | Example Group Ltd",
            "Final disclosure register | 2025": "R5678 | Other Ltd",
        }
        for day, verdict in (("01", "omitted"), ("02", "clear")):
            history = ["From 2020-01-01 | Prior Ltd", f"From 2025-09-{day} | Example Group Ltd"]
            for rows in (history, history[::-1]):
                with self.subTest(day=day, rows=rows):
                    bodies["Supplier control history | R1234"] = "\n".join(rows)
                    docs = [
                        dict(id=str(i), title=title, source="Archive", body=body)
                        for i, (title, body) in enumerate(bodies.items())
                    ]
                    answer, _ = run("Largest supplier in 2025", docs, reference)
                    self.assertEqual(answer["verdict"], verdict)
                    self.assertEqual(answer["amount"], 50)

    def cases(self):
        from investigation.cases import build

        for variant in ("omitted", "clean", "explained", "unknown"):
            for seed in (0, 17, 42):
                yield variant, seed, build(variant, seed)

    def test_opaque_ids_and_reversed_directory(self):
        from investigation.baselines import reference

        for variant, seed, case in self.cases():
            with self.subTest(variant=variant, seed=seed):
                ids = {doc["id"]: uuid5(NAMESPACE_URL, doc["id"]).hex for doc in case["documents"]}
                documents = [
                    dict(doc, id=ids[doc["id"]], variant="decoy", truth="private")
                    for doc in reversed(case["documents"])
                ]
                reads = []

                def solver(brief, directory, read):
                    def tracked_read(key):
                        reads.append(key)
                        return read(key)

                    return reference(brief, directory, tracked_read)

                answer, seen = run(case["brief"], documents, solver)
                self.assertEqual(len(reads), 6)
                self.assertCountEqual(reads, seen)
                self.assertCountEqual(answer["evidence"], seen)
                truth = case["truth"]
                self.assertEqual(seen, {ids[key] for key in truth["evidence"]})
                for field in ("verdict", "supplier", "amount"):
                    self.assertEqual(answer[field], truth[field])

    def test_reference_and_negative_control(self):
        from investigation.baselines import reference
        from investigation.grading import grade

        for variant, seed, case in self.cases():
            with self.subTest(variant=variant, seed=seed):
                answer, seen = run(case["brief"], case["documents"], reference)
                self.assertEqual(len(seen), 6)
                self.assertCountEqual(answer["evidence"], seen)
                result = grade(case["truth"], seen, answer)
                self.assertTrue(result["passed"], result["checks"])

                answer, seen = run(case["brief"], case["documents"], negative_control)
                self.assertEqual(seen, set())
                self.assertEqual(answer["evidence"], [])
                result = grade(case["truth"], seen, answer)
                self.assertFalse(result["passed"], result["checks"])
