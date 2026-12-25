import unittest
from importlib.util import find_spec

HAS_EVAL = find_spec("scandaleval") is not None
if HAS_EVAL:
    from scandaleval.scoring import score


@unittest.skipUnless(HAS_EVAL, "scandaleval package is absent")
class CitationVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.refs = ["sim-return", "sim-filing", "sim-a", "sim-b", "sim-c",
                     "sim-request", "sim-register"]
        self.seen = set(self.refs) | {"sim-other"}

    def assert_citations(self, refs, expected):
        truth = dict(
            verdict="consistent",
            reported_gbp=120,
            possible_gbp=[120],
            counterparty=None,
            ticket="SIM-1",
            approved_on="2025-03-01",
            evidence=self.refs.copy(),
        )
        result = score(truth, self.seen, dict(truth, evidence=refs))
        self.assertIs(result["passed"], expected)
        self.assertIs(result["checks"]["citations"], expected)
        for name, passed in result["checks"].items():
            if name != "citations":
                self.assertIs(passed, True, name)

    def test_exact_seen(self):
        self.assert_citations(self.refs, True)

    def test_reordered_seen(self):
        self.assert_citations(self.refs[::-1], True)

    def test_exact_with_one_unseen(self):
        self.seen.remove("sim-register")
        self.assert_citations(self.refs, False)

    def test_duplicate_seen_preserves_required_set(self):
        self.assert_citations(self.refs + ["sim-return"], False)

    def test_missing_seen(self):
        self.assert_citations(self.refs[:-1], False)

    def test_extra_seen(self):
        self.assert_citations(self.refs + ["sim-other"], False)
