import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scandalgen import F, Infeasible, planner, verify
from scandalgen.demo import create


class PlannerReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        demo = Path(__file__).resolve().parents[1] / "data/demo.json"
        cls.graph = create(Path(tmp.name) / "demo.sqlite", demo)

    def setUp(self):
        self.events = []

    def generate(self, **kwargs):
        return F(self.graph, "03082062", "controller_exposure", log=self.events.append, **kwargs)

    @patch.object(planner, "call_llm", wraps=planner.offline)
    def test_replay_uses_recorded_reply(self, provider):
        case = self.generate()
        provider.assert_called_once()
        self.assertEqual(verify(self.graph, case.payload), case.proof)
        provider.assert_called_once()

    @patch.object(planner, "call_llm", return_value="invalid")
    def test_invalid_output_exhausts_budget(self, provider):
        with self.assertRaisesRegex(Infeasible, "planning exhausted"):
            self.generate(attempts=2)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual([e["attempt"] for e in self.events if e["event"] == "rejected"], [1, 2])
        self.assertEqual(self.events[-1]["event"], "infeasible")

    @patch.object(planner, "call_llm", return_value='{"infeasible":"unavailable"}')
    def test_decline_stops_planning(self, provider):
        with self.assertRaisesRegex(Infeasible, "unavailable"):
            self.generate()
        provider.assert_called_once()
        self.assertEqual(self.events[-1]["event"], "declined")

    @patch.object(planner, "call_llm", side_effect=TimeoutError("provider timeout"))
    def test_timeout_propagates_without_retry(self, provider):
        with self.assertRaisesRegex(TimeoutError, "provider timeout") as caught:
            self.generate()
        self.assertIs(caught.exception, provider.side_effect)
        provider.assert_called_once()
        self.assertEqual(self.events[-1]["event"], "provider_failure")
        self.assertEqual(self.events[-1]["error"], "TimeoutError")
