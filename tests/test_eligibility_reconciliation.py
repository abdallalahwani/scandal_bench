import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from examples.eligibility import count, outcomes
from scandalgen import Graph, planner
from scandalgen.bulk import SCHEMA
from scandalgen.model import Recipe


class EligibilityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "synthetic.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA)
            db.execute("CREATE TABLE link(record, child, parent)")
            db.executemany(
                "INSERT INTO meta VALUES (?, ?)", [("snapshot", "2025-12-31"), ("id", "synthetic")]
            )

            def file(company, *anchors, period="2024-12-31", value=100000):
                facts = [
                    dict(tag="test:" + anchor, date=period, value=value, unit="GBP")
                    for anchor in anchors
                ]
                db.execute(
                    "INSERT INTO filing(id, company, period, available, facts) VALUES (?,?,?,?,?)",
                    (f"F:{db.total_changes}", company, period, "2025-06-30", json.dumps(facts)),
                )

            for company in ("BOTH", "AMENDED", "00000001", "INACTIVE", "EXTRA", "STALE"):
                status = "Dissolved" if company == "INACTIVE" else "Active"
                db.execute("INSERT INTO company(number, status) VALUES (?,?)", (company, status))
            file("BOTH", "CashBankOnHand", "TradeDebtorsTradeReceivables", period="2023-12-31")
            file("BOTH", "CashBankOnHand", "CashBankOnHand", "TotalInventories")
            file("AMENDED", "TotalInventories")
            file("AMENDED", "TotalInventories")
            file("00000001", "CashBankOnHand", value=100)
            file("INACTIVE", "CashBankOnHand")
            file("EXTRA", "CurrentAssets", "Debtors")
            file("STALE", "CashBankOnHand", period="2023-12-31")
            file("STALE", "Equity")
            db.commit()
        self.graph = Graph(path)

    def test_ordered_records_reconstruct_report(self):
        records = list(outcomes(self.graph))
        no_option = (
            "no eligible recipe with a current GBP anchor, time coverage "
            "and required relationships"
        )
        self.assertEqual(
            records,
            [
                dict(company="00000001", eligible=False, reason=no_option),
                dict(
                    company="AMENDED",
                    eligible=False,
                    reason="multiple accounts for period. Resolve amendments",
                ),
                dict(
                    company="BOTH",
                    eligible=True,
                    recipes=["inventory_eligibility", "restricted_cash"],
                ),
                dict(
                    company="INACTIVE",
                    eligible=False,
                    reason="target must be active at the snapshot",
                ),
                dict(company="STALE", eligible=False, reason=no_option),
            ],
        )
        for record in records:
            self.assertIsInstance(record["eligible"], bool)
        self.assertEqual(
            count(self.graph),
            dict(
                base=self.graph.id,
                candidates=len(records),
                eligible=sum(r["eligible"] for r in records),
                recipes=Counter(
                    recipe for r in records if r["eligible"] for recipe in r["recipes"]
                ),
                exclusions=Counter(r["reason"] for r in records if not r["eligible"]),
            ),
        )

    def test_screening_is_lazy(self):
        with patch.object(planner, "context", wraps=planner.context) as screen:
            with closing(outcomes(self.graph)) as records:
                screen.assert_not_called()
                self.assertEqual(next(records)["company"], "00000001")
                screen.assert_called_once()

    def test_cli_default_and_json_lines(self):
        command = [sys.executable, "-B", "-m", "examples.eligibility", str(self.graph.path)]
        default = subprocess.check_output(command, text=True)
        self.assertEqual(default, json.dumps(count(self.graph), indent=2) + "\n")
        lines = subprocess.check_output([*command, "--outcomes"], text=True).splitlines()
        self.assertEqual([json.loads(line) for line in lines], list(outcomes(self.graph)))

    def test_distinct_outcomes_and_overlapping_recipes(self):
        report = count(self.graph)
        self.assertEqual(report["base"], "synthetic")
        self.assertEqual(report["candidates"], 5)
        self.assertEqual(report["eligible"], 1)
        self.assertEqual(report["recipes"], {"restricted_cash": 1, "inventory_eligibility": 1})
        self.assertEqual(
            report["exclusions"],
            {
                "multiple accounts for period. Resolve amendments": 1,
                "target must be active at the snapshot": 1,
                "no eligible recipe with a current GBP anchor, time coverage "
                "and required relationships": 2,
            },
        )
        self.assertEqual(
            report["candidates"], report["eligible"] + sum(report["exclusions"].values())
        )

    def test_replacement_catalogue_matches_exact_local_tag(self):
        spec = planner.catalogue()["restricted_cash"].model_dump(mode="json")
        spec.update(id="debtors", anchor="Debtors")
        recipe = Recipe.model_validate_json(json.dumps(spec))
        with patch.object(planner, "catalogue", return_value={recipe.id: recipe}):
            report = count(self.graph)
        self.assertEqual(report["candidates"], 1)
        self.assertEqual(report["eligible"], 1)
        self.assertEqual(report["recipes"], {"debtors": 1})
        self.assertEqual(report["exclusions"], {})

    def test_empty_catalogue(self):
        with patch.object(planner, "catalogue", return_value={}):
            self.assertEqual(
                count(self.graph),
                dict(base="synthetic", candidates=0, eligible=0, exclusions={}, recipes={}),
            )

    def test_new_catalogue_anchor(self):
        recipes = planner.catalogue()
        spec = recipes["restricted_cash"].model_dump(mode="json")
        spec.update(id="screen", anchor="CurrentAssets")
        recipes["screen"] = Recipe.model_validate_json(json.dumps(spec))
        with patch.object(planner, "catalogue", return_value=recipes):
            report = count(self.graph)
        self.assertEqual(report["candidates"], 6)
        self.assertEqual(report["eligible"], 2)
        self.assertEqual(
            report["recipes"], {"restricted_cash": 1, "inventory_eligibility": 1, "screen": 1}
        )
