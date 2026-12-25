"""Recover the answer using only the public catalogue and six record bodies."""

import re
import unittest
from collections import Counter

from investigation.cases import build

VERDICTS = {"omitted": "omitted", "clean": "clear", "explained": "clear", "unknown": "insufficient"}
SEEDS = (0, 1, 17, 42, 103)
CONTROL = r"From (unknown|\d{4}-\d\d-\d\d) \| (.+)"


class SupplierCaseTests(unittest.TestCase):
    def test_schema_and_public_metadata(self):
        for seed in SEEDS:
            baseline = None
            register_counts = set()
            for variant in VERDICTS:
                with self.subTest(seed=seed, variant=variant):
                    case = build(variant, seed=seed)
                    self.assertEqual(case, build(variant, seed=seed))
                    self.assertIsInstance(case["brief"], str)
                    self.assertTrue(case["brief"].strip())
                    docs = case["documents"]
                    self.assertIsInstance(docs, list)
                    self.assertTrue(14 <= len(docs) <= 18)
                    self.assertEqual(len({d["id"] for d in docs}), len(docs))
                    for doc in docs:
                        self.assertEqual(set(doc), {"id", "title", "source", "body"})
                        self.assertTrue(all(isinstance(v, str) and v.strip() for v in doc.values()))
                        self.assertRegex(doc["id"], r"^D[0-9]{2}$")
                    metadata = case["brief"], [(d["id"], d["title"], d["source"]) for d in docs]
                    if baseline is None:
                        baseline = metadata
                    self.assertEqual(metadata, baseline)
                    register, = (d for d in docs if d["title"] == "Final disclosure register | 2025")
                    register_counts.add(len(re.findall(r"^R\d{4} \| ", register["body"], re.M)))
            self.assertEqual(len(register_counts), 1)

    def test_no_fixed_winner_position_date_or_rank(self):
        for half in ("H1", "H2"):
            dates = set()
            positions_by_rank = {}
            for seed in range(64):
                case = build("omitted", seed)
                bodies = {d["title"]: d["body"] for d in case["documents"]}
                directory = bodies["Supplier directory | 2025"].splitlines()
                vendor, = (line.split(" | ")[0] for line in directory
                           if line.split(" | ")[1] == case["truth"]["supplier"])
                payments = re.findall(
                    r"^(2025-\d\d-\d\d) \| (V\d{3}) \| GBP (\d+)$",
                    bodies[f"Settled payments | {half} 2025"], re.M,
                )
                position, = (i for i, row in enumerate(payments) if row[1] == vendor)
                day, _, amount = payments[position]
                dates.add(day)
                rank = 1 + sum(int(row[2]) > int(amount) for row in payments)
                positions_by_rank.setdefault(rank, set()).add(position)
            self.assertGreater(len(dates), 20)
            self.assertGreaterEqual(len(positions_by_rank), 3)
            self.assertGreaterEqual(sum(len(p) >= 3 for p in positions_by_rank.values()), 2)

    def test_background_mentions_do_not_identify_the_winner(self):
        sole_absences = set()
        for seed in range(100):
            case = build("omitted", seed)
            docs = case["documents"]
            directory, = (d["body"] for d in docs if d["title"] == "Supplier directory | 2025")
            background = "\n".join(
                d["body"] for d in docs
                if d["id"] not in case["truth"]["evidence"]
                and not d["title"].startswith("Supplier control history | ")
            )
            absent = [
                name for vendor, name, reg in re.findall(r"^(V\d+) \| (.+) \| (R\d+)$", directory, re.M)
                if all(key not in background for key in (vendor, name, reg))
            ]
            if len(absent) == 1:
                sole_absences.add(absent[0] == case["truth"]["supplier"])
        self.assertEqual(sole_absences, {True, False})

    def test_control_templates_do_not_single_out_the_subject(self):
        for variant in VERDICTS:
            openings, changes = set(), set()
            for seed in range(24):
                case = build(variant, seed)
                histories = {
                    doc["id"]: re.findall(CONTROL, doc["body"])
                    for doc in case["documents"]
                    if doc["title"].startswith("Supplier control history | ")
                }
                subject, = set(histories).intersection(case["truth"]["evidence"])
                history = histories[subject]
                self.assertGreaterEqual(list(histories.values()).count(history), 2)
                self.assertEqual(sum(h[-1][0] == "unknown" for h in histories.values()), 2)
                openings.add(history[0][0])
                changes.add(history[-1][0])
            self.assertGreater(len(openings), 1)
            if variant != "unknown":
                self.assertGreater(len(changes), 1)

    def test_reconstruct_answers(self):
        for seed in SEEDS:
            for variant, expected in VERDICTS.items():
                with self.subTest(seed=seed, variant=variant):
                    case = build(variant, seed=seed)
                    scenario, supplier, amount, evidence = self.reconstruct(case["documents"])
                    self.assertEqual(scenario, variant)
                    truth = case["truth"]
                    self.assertEqual(set(truth), {"verdict", "supplier", "amount", "evidence", "explanation"})
                    self.assertEqual(truth["verdict"], expected)
                    self.assertEqual(truth["supplier"], supplier)
                    self.assertIs(type(truth["amount"]), int)
                    self.assertEqual(truth["amount"], amount)
                    self.assertCountEqual(truth["evidence"], evidence)
                    self.assertIsInstance(truth["explanation"], str)
                    self.assertTrue(truth["explanation"].strip())

    def reconstruct(self, docs):
        reads = []

        def rows(title, pattern):
            doc, = (d for d in docs if d["title"] == title)
            reads.append(doc["id"])
            self.assertLessEqual(len(reads), 12)
            return re.findall(f"^{pattern}$", doc["body"], re.MULTILINE)

        totals = Counter()
        payments = []
        leaders = set()
        for half in ("H1", "H2"):
            entries = rows(f"Settled payments | {half} 2025", r"(2025-\d\d-\d\d) \| (V\d{3}) \| GBP (\d+)")
            self.assertTrue(entries)
            leaders.add(max(entries, key=lambda row: int(row[2]))[1])
            for day, vendor, amount in entries:
                totals[vendor] += int(amount)
                payments.append((day, vendor))
        winner, = [v for v in totals if totals[v] == max(totals.values())]
        self.assertEqual(len(leaders), 2)
        self.assertNotIn(winner, leaders)
        directory = rows("Supplier directory | 2025", r"(V\d{3}) \| (.+) \| (R\d{4})")
        self.assertCountEqual([v for v, _, _ in directory], totals.keys())
        self.assertEqual(len({reg for _, _, reg in directory}), len(directory))
        (supplier, registration), = [(name, reg) for v, name, reg in directory if v == winner]
        (since, buyer), = rows("Buyer control history | 2025", CONTROL)
        history = rows(f"Supplier control history | {registration}", CONTROL)
        start, controller = history[-1]
        self.assertEqual(controller, buyer)
        self.assertNotIn(buyer, [name for _, name in history[:-1]])
        dates = [day for day, vendor in payments if vendor == winner]
        self.assertLessEqual(since, min(dates))
        register = rows("Final disclosure register | 2025", r"(R\d{4}) \| (.+)")
        self.assertEqual(len(dict(register)), len(register))
        disclosed = (registration, supplier) in register
        self.assertEqual(disclosed, registration in dict(register))
        if start == "unknown":
            self.assertFalse(disclosed)
            # Either effective date is consistent with the certified year endpoints.
            self.assertTrue(any(day >= "2025-07-01" for day in dates))
            self.assertFalse(any(day >= "2025-11-20" for day in dates))
            scenario = "unknown"
        elif start > max(dates):
            self.assertFalse(disclosed)
            scenario = "clean"
        else:
            self.assertLess(min(dates), start)
            scenario = "explained" if disclosed else "omitted"
        self.assertEqual(len(set(reads)), 6)
        return scenario, supplier, totals[winner], reads

    def test_invalid_variant(self):
        with self.assertRaises(ValueError):
            build("invalid")
