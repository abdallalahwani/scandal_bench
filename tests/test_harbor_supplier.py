import json
import tempfile
import unittest
from pathlib import Path

from harbor_adapter.audit import audit
from harbor_adapter.export import VARIANTS, emit, scenario, task_id
from harbor_adapter.report import summarize


class HarborSupplier(unittest.TestCase):
    def test_only_one_fact_changes(self):
        for seed in range(100):
            for a, b, title in [("before", "on", "Settled payments | H2 2025"),
                                ("after", "unrelated", "Buyer control history | 2025")]:
                x, y = scenario(seed, a), scenario(seed, b)
                self.assertEqual(x["brief"], y["brief"])
                for field in ("supplier", "amount", "evidence"):
                    self.assertEqual(x["truth"][field], y["truth"][field])
                self.assertEqual({x["truth"]["verdict"], y["truth"]["verdict"]}, {"clear", "omitted"})
                delta = [(p, q) for p, q in zip(x["documents"], y["documents"], strict=True) if p != q]
                self.assertEqual(len(delta), 1)
                (left, right), = delta
                self.assertEqual(left["title"], title)
                self.assertEqual(dict(left, body=right["body"]), right)
                self.assertEqual(sum(l != r for l, r in zip(left["body"].splitlines(),
                                                           right["body"].splitlines(), strict=True)), 1)

    def test_probe_and_controls(self):
        data = audit(20)
        self.assertEqual(data["passed"]["reference"], data["denominators"])
        self.assertEqual(data["passed"]["shortcut"]["original"], 80)
        for group in ("timing_pairs", "identity_pairs"):
            self.assertEqual(data["passed"]["shortcut"][group], 0)

    def test_portable_export(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "export"
            emit(root, [42])
            for task in root.iterdir():
                index = json.loads((task / "environment/index.json").read_text())
                self.assertEqual(set(index), {"brief", "documents"})
                self.assertEqual(len(index["documents"]), 16)
                self.assertTrue(all(set(r) == {"id", "title", "source"} for r in index["documents"]))
                self.assertFalse(list((task / "environment").rglob("gold.json")))
                self.assertTrue((task / "tests/test.sh").stat().st_mode & 0o111)

    def test_group_reporting(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for variant in VARIANTS:
                name = task_id(42, variant)
                folder = root / name
                folder.mkdir()
                value = int(variant != "before")
                (folder / "result.json").write_text(json.dumps(
                    dict(task_name=name, verifier_result=dict(rewards=dict(reward=value)))))
            report = summarize(root, [42])
            self.assertEqual(report["cases_passed"], 7)
            self.assertEqual(report["all_eight_passed"], 0)
            self.assertEqual(report["timing_pairs_passed"], 0)
            self.assertEqual(report["identity_pairs_passed"], 1)
            with self.assertRaises(ValueError):
                summarize(root, [42, 704])
