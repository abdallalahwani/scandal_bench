import io
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path

from examples import evidence_swap as diagnostic
from scandalgen.demo import create
from scandalgen.support import encode


def line(view, item):
    return next(
        row for node in view["nodes"] for row in node["lines"] if row["item"] == item
    )


class EvidenceSwapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        fixture = Path(__file__).resolve().parents[1] / "data/demo.json"
        cls.graph = create(Path(directory.name) / "demo.sqlite", fixture)

    def setUp(self):
        self.pair = diagnostic.make_pair(self.graph, 1)

    def test_matched_in_either_order(self):
        before = self.graph.path.read_bytes()
        directions = set()
        for seed in (1, 11):
            pair = diagnostic.make_pair(self.graph, seed)
            diagnostic.check_pair(self.graph, pair)
            diagnostic.check_pair(self.graph, pair[::-1])
            first, second = pair
            self.assertEqual(diagnostic.shortcuts(first), diagnostic.shortcuts(second))
            self.assertEqual(first["edges"], second["edges"])
            for left, right in zip(first["nodes"], second["nodes"], strict=True):
                if left["title"] != diagnostic.REGISTER:
                    self.assertEqual(left, right)
                    continue
                self.assertEqual(left["id"], right["id"])
                amounts = [row["amount"] for row in left["lines"]]
                self.assertNotEqual(*amounts)
                self.assertEqual(amounts[::-1], [row["amount"] for row in right["lines"]])
            for view in pair:
                self.assertEqual(set(view), {"base", "notice", "root", "nodes", "edges"})
                for token in ("seed", "variant", "proof", "ledgers", "consistent", "misstatement"):
                    self.assertNotIn(token, encode(view))
                verdict, citations = diagnostic.reconcile(self.graph.apply(view))
                if verdict == "consistent":
                    directions.add(
                        citations["Effective by close"][1] > citations["Effective after close"][1]
                    )
        self.assertEqual(directions, {True, False})
        self.assertEqual(self.graph.path.read_bytes(), before)
        self.assertFalse(self.graph.view["nodes"])

    def test_reject_shortcut_drift(self):
        for field in ("claim", "metadata", "order", "edge", "amount"):
            with self.subTest(field=field):
                first, second = deepcopy(self.pair)
                if field == "claim":
                    line(second, "Designated cash at close")["amount"] += 1
                elif field == "metadata":
                    second["nodes"][0]["prepared"] = "2020-01-01"
                elif field == "order":
                    second["nodes"].reverse()
                elif field == "edge":
                    second["edges"].pop()
                else:
                    line(second, "Effective by close")["amount"] += 1
                with self.assertRaisesRegex(ValueError, "unexpected changes"):
                    diagnostic.check_pair(self.graph, [first, second])

    def test_reject_shared_metadata_drift(self):
        for change, error in [
            (lambda v: v.update(notice=""), "simulation notice"),
            (lambda v: v.update(proof={}), "view fields"),
            (lambda v: v["nodes"][0].update(seed=1), "schedule fields"),
            (lambda v: v["nodes"][0].update(kind="other"), "schedule fields"),
            (lambda v: v["nodes"][0]["lines"][0].update(seed=1), "line fields"),
            (lambda v: v["edges"][0].update(seed=1), "edge fields"),
        ]:
            with self.subTest(error=error):
                pair = deepcopy(self.pair)
                for view in pair:
                    change(view)
                with self.assertRaisesRegex(ValueError, error):
                    diagnostic.check_pair(self.graph, pair)

    def test_reject_shared_seed_in_schedule_id(self):
        replacement = "S:seed=123"
        for view in self.pair:
            node = next(n for n in view["nodes"] if n["title"] == diagnostic.REGISTER)
            original = node["id"]
            node["id"] = replacement
            for edge in view["edges"]:
                for endpoint in ("from", "to"):
                    if edge[endpoint] == original:
                        edge[endpoint] = replacement
        with self.assertRaisesRegex(ValueError, "invalid schedule ID"):
            diagnostic.check_pair(self.graph, self.pair)

    def test_no_change_or_equal_allocation(self):
        first = self.pair[0]
        with self.assertRaisesRegex(ValueError, "unexpected changes"):
            diagnostic.check_pair(self.graph, [first, first])
        line(first, "Effective by close")["amount"] = line(first, "Effective after close")["amount"]
        with self.assertRaisesRegex(ValueError, "ineffective swap"):
            diagnostic.swap(first)

    def test_equal_bags_but_different_line_lengths(self):
        view = self.pair[0]
        line(view, "Effective by close")["amount"] = 100
        with self.assertRaisesRegex(ValueError, "shortcut mismatch"):
            diagnostic.check_pair(self.graph, [view, diagnostic.swap(view)])

    def test_same_wrong_claim_in_both(self):
        for view in self.pair:
            line(view, "Designated cash at close")["amount"] += 1
        with self.assertRaisesRegex(ValueError, "opposite verdicts"):
            diagnostic.check_pair(self.graph, self.pair)

    def test_check_visible_citations_and_verdict(self):
        first, second = self.pair
        verdict, citations = diagnostic.reconcile(self.graph.apply(first))
        opposite, stale = diagnostic.reconcile(self.graph.apply(second))
        self.assertNotEqual(verdict, opposite)
        item = "Effective by close"
        wrong = dict(citations)
        wrong[item] = (citations["Opening designation"][0], citations[item][1])
        missing = dict(citations)
        del missing[item]
        unknown = dict(citations)
        unknown[item] = ("S:missing", citations[item][1])
        for answer, error in [
            ((verdict, stale), "wrong cited amount"),
            ((verdict, wrong), "wrong cited schedule"),
            ((verdict, unknown), "unknown citation"),
            ((verdict, missing), "missing or extra"),
            ((opposite, citations), "wrong verdict"),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                diagnostic.check_answer(self.graph, first, answer)

    def test_cli_only_reports_aggregate(self):
        with redirect_stdout(io.StringIO()) as output:
            diagnostic.main()
        self.assertEqual(output.getvalue(), "Fictional fixture checks passed for 2 matched pairs.\n")
