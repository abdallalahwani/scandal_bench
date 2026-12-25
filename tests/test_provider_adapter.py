import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scandalgen import F, Infeasible, planner, verify
from scandalgen.demo import create
from scandalgen.provider_adapter import make_provider


class ProviderAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        demo = Path(__file__).resolve().parents[1] / "data/demo.json"
        cls.graph = create(Path(tmp.name) / "demo.sqlite", demo)

    def setUp(self):
        self.send = Mock()
        self.provider = make_provider(self.send, timeout=2.5)

    def generate(self, **kwargs):
        return F(self.graph, "03082062", "controller_exposure", provider=self.provider, **kwargs)

    def test_preserves_prompt_timeout_and_raw_reply(self):
        prompt = ' { "request": "£" }\n'
        reply = ' {"a":1,"a":2}\n'
        self.send.return_value = {"text": reply}
        self.assertEqual(self.provider(prompt), reply)
        self.send.assert_called_once_with(
            messages=[{"role": "user", "content": prompt}], timeout=2.5
        )

    def test_timeout_propagates_without_retry(self):
        self.send.side_effect = TimeoutError("transport timeout")
        with self.assertRaises(TimeoutError) as caught:
            self.generate()
        self.assertIs(caught.exception, self.send.side_effect)
        self.send.assert_called_once()

    def test_malformed_output_exhausts_budget(self):
        self.send.return_value = {"text": "invalid"}
        with self.assertRaisesRegex(Infeasible, "planning exhausted"):
            self.generate(attempts=2)
        self.assertEqual(self.send.call_count, 2)

    def test_immediate_decline(self):
        self.send.return_value = {"text": '{"infeasible":"unavailable"}'}
        with self.assertRaisesRegex(Infeasible, "unavailable"):
            self.generate()
        self.send.assert_called_once()

    @patch.object(planner, "call_llm", side_effect=AssertionError("unexpected fallback"))
    def test_feedback_repair_and_replay(self, fallback):
        def repair(*, messages, timeout):
            prompt = messages[0]["content"]
            feedback = json.loads(prompt)["feedback"]
            if not feedback:
                return {"text": "{}"}
            self.assertEqual(feedback[0]["attempt"], 1)
            self.assertTrue(feedback[0]["reason"])
            return {"text": planner.offline(prompt)}

        self.send.side_effect = repair
        case = self.generate()
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(len(case.payload["transcript"]), 2)
        self.assertEqual(verify(self.graph, case.payload), case.proof)
        self.assertEqual(self.send.call_count, 2)
        fallback.assert_not_called()
