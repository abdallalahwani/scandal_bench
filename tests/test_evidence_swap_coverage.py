import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples import evidence_swap as swap
from examples import evidence_swap_coverage as coverage
from scandalgen.demo import create
from scandalgen.support import Infeasible


class EvidenceSwapCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        fixture = Path(__file__).resolve().parents[1] / "data/demo.json"
        cls.graph = create(Path(directory.name) / "demo.sqlite", fixture)

    def test_full_coverage_and_read_only_graph(self):
        before = self.graph.path.read_bytes()
        with patch.object(swap, "make_pair", wraps=swap.make_pair) as generate:
            result = coverage.audit(self.graph)
        self.assertEqual([call.args[1] for call in generate.call_args_list], list(range(100)))
        self.assertEqual(result, {
            "attempts": 100, "equal_releases": 1, "valid": 99, "greater": 37, "less": 62,
            "scores": {
                "positional": {"consistent": 37, "misstatement": 37, "both": 37},
                "arithmetic": {"consistent": 99, "misstatement": 99, "both": 99},
            },
        })
        self.assertEqual(self.graph.path.read_bytes(), before)
        self.assertEqual(self.graph.view, {"nodes": [], "edges": []})

    def test_seed_65_is_an_ineffective_swap(self):
        with patch.object(swap, "swap", wraps=swap.swap) as exchange:
            with self.assertRaisesRegex(Infeasible, "^ineffective swap$"):
                swap.make_pair(self.graph, 65)
            view, = exchange.call_args.args
            register, = (node for node in view["nodes"] if node["title"] == swap.REGISTER)
            early, late = register["lines"]
            self.assertEqual(early["amount"], late["amount"])
        with patch.object(coverage, "score_pair") as score:
            result = coverage.audit(self.graph, [65])
            score.assert_not_called()
        self.assertEqual(result["equal_releases"], 1)
        self.assertEqual(result["valid"], 0)

    def test_unexpected_errors_propagate(self):
        for error in (Infeasible("solver indeterminate"), ValueError("ineffective swap")):
            with patch.object(swap, "make_pair", side_effect=error):
                with self.assertRaises(type(error)):
                    coverage.audit(self.graph, [1])
        with patch.object(swap, "check_pair", side_effect=Infeasible("ineffective swap")):
            with self.assertRaisesRegex(Infeasible, "ineffective swap"):
                coverage.audit(self.graph, [1])
        with patch.object(coverage, "prove", return_value="insufficient"):
            with self.assertRaisesRegex(Infeasible, "unexpected verified verdicts"):
                coverage.audit(self.graph, [1])

    def test_order_independence_and_rule(self):
        directions = set()
        for seed in (1, 11):
            pair = swap.make_pair(self.graph, seed)
            greater, scores = coverage.score_pair(self.graph, pair)
            self.assertEqual(coverage.score_pair(self.graph, pair[::-1]), (greater, scores))
            directions.add(greater)
            for label in ("consistent", "misstatement"):
                self.assertEqual(scores["positional"][label], greater)
                self.assertTrue(scores["arithmetic"][label])
        self.assertEqual(directions, {True, False})
        self.assertEqual(coverage.audit(self.graph, [1, 65, 11]),
                         coverage.audit(self.graph, [11, 65, 1]))

    def test_predictors_receive_only_one_visible_amount_map(self):
        pair = swap.make_pair(self.graph, 1)
        expected = []
        for view in pair:
            _, citations = swap.reconcile(self.graph.apply(view))
            expected.append({item: amount for item, (_, amount) in citations.items()})
        with (
            patch.object(coverage, "positional", wraps=coverage.positional) as shortcut,
            patch.object(coverage, "arithmetic", return_value="consistent") as calculation,
        ):
            with patch.object(swap, "make_pair", return_value=pair):
                result = coverage.audit(self.graph, [1])
        for predictor in (shortcut, calculation):
            self.assertEqual(predictor.call_count, 2)
            for call, amounts in zip(predictor.call_args_list, expected, strict=True):
                self.assertEqual(call.args, (amounts,))
                self.assertEqual(call.kwargs, {})
        # A deliberately wrong predictor must not change the evaluator's labels.
        self.assertEqual(result["scores"]["arithmetic"],
                         {"consistent": 1, "misstatement": 0, "both": 0})

    def test_cli_is_deterministic_and_aggregate_only(self):
        for _ in range(2):
            with redirect_stdout(io.StringIO()) as output:
                coverage.main()
            self.assertEqual(output.getvalue().splitlines(), [
                "Fictional demo coverage, seeds 0 through 99",
                "Attempts 100, rejected (equal releases) 1, valid pairs 99",
                "Consistent view, by-close > after-close 37, by-close < after-close 62",
                "Positional rule predicts consistent exactly when by-close > after-close.",
                "Correct/total on valid pairs only",
                "positional: consistent 37/99, misstatement 37/99, all views 74/198, "
                "both correct 37/99",
                "arithmetic: consistent 99/99, misstatement 99/99, all views 198/198, "
                "both correct 99/99",
                "One fictional policy and fixture. No model evaluation or generalization claim.",
            ])
