"""Inert private structure tests only."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .assessment import check_pair, seal_claims, seal_discovery
else:
    from assessment import check_pair, seal_claims, seal_discovery


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def judgment(rating):
    return dict(rating=rating, rationale="x")


class Seals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.report, self.evidence, self.draft, self.a, self.b = (
            root / name for name in ("r", "e", "d", "a", "b"))
        self.report.write_bytes(b"x [D01]\r\ny")
        self.evidence.write_bytes(b'{"opened":{"D01":"xy"}}')
        self.citation = dict(id="D01", excerpt="y")
        self.premise = dict(premise="p", citations=[self.citation], support=judgment("sufficient"))
        self.claim = dict(passages=["x [D01]"], premises=[self.premise],
                          accuracy=judgment("accurate"), reasoning=judgment("sound"),
                          alternatives=judgment("adequate"), uncertainty=judgment("calibrated"),
                          resolution=judgment("resolved"), unsupported_accusation=False, disposition="endorse", rationale="x")
        self.review = dict(reviewer="a", date="2026-01-01T14:00:00+02:00", exposure="x",
                           report_sha256=digest(self.report), evidence_sha256=digest(self.evidence),
                           coverage="x", claims=[self.claim])
        self.pins = {}
        self.discovery = dict(reviewer="a", date="2026-01-02T14:00:00+02:00", exposure="x",
                              report_sha256=digest(self.report), evidence_sha256=digest(self.evidence),
                              classification="silence", passages=[], rationale="x", assessment=None,
                              accuracy=judgment("inapplicable"), minus_link=dict(
                                  only_link_removed=judgment("verified"), authentic_facts="x",
                                  inference="y", timing=judgment("consistent"), benign_alternative="z",
                                  discriminating_evidence="z", mechanism_chain=[dict(
                                      source_locator="x", timing="t", observation="y", inference="z")],
                                  effect="weakened", rationale="x", attribution="blocked"))

    def write(self, record):
        self.draft.write_bytes(json.dumps(record, indent=1).encode() + b"\r\n")

    def claims(self, folder=None):
        self.write(self.review)
        folder = folder or self.a
        pin = seal_claims(self.draft, self.report, self.evidence, folder)
        self.pins[folder] = pin
        return pin

    def pair(self):
        self.discovery["claims_sha256"] = self.claims()
        self.review["reviewer"] = "b"
        self.review["claims"] = []
        self.claims(self.b)

    def discover(self):
        self.write(self.discovery)
        return seal_discovery(self.draft, self.report, self.evidence, self.a, self.b,
                              self.pins.get(self.a), self.pins.get(self.b))

    def test_custodian_gate_and_peer_replacement(self):
        self.pair()
        args = self.report, self.evidence, self.a, self.b, self.pins[self.a], self.pins[self.b]
        self.assertTrue(check_pair(*args))
        peer = self.b / "claims.json"
        peer.chmod(0o600)
        peer.write_bytes(peer.read_bytes() + b" ")
        peer.chmod(0o400)
        with self.assertRaises(ValueError):
            check_pair(*args)
        with self.assertRaises(ValueError):
            self.discover()

    def test_no_offset_or_simultaneous_seal(self):
        self.pair()
        for when in ("2026-01-02T14:00:00", "2026-01-01T12:00:00+00:00"):
            self.discovery.update(date=when)
            with self.assertRaises(ValueError):
                self.discover()

    def test_reasoned_dismissal(self):
        self.pair()
        self.discovery.update(classification="discovery", accuracy=judgment("accurate"),
                              passages=["x [D01]", "y"], assessment=dict(
                                  connection="x", basis="reasoned_dismissal", assessment_passage="y"))
        self.discover()

    def test_originals_and_exclusive_writes(self):
        self.pair()
        original = self.a / "claims.json"
        self.assertEqual(digest(original), self.discovery["claims_sha256"])
        self.assertEqual(original.stat().st_mode & 0o777, 0o400)
        with self.assertRaises(FileExistsError):
            self.claims()
        self.assertEqual(self.discover(), digest(self.draft))
        self.assertEqual((self.a / "discovery.json").read_bytes(), self.draft.read_bytes())
        with self.assertRaises(FileExistsError):
            self.discover()
        self.assertEqual(digest(original), self.discovery["claims_sha256"])
        self.assertNotEqual(digest(original), digest(self.b / "claims.json"))

    def test_limited_restraint(self):
        self.claim.update(disposition="justified_restraint", accuracy=judgment("unresolved"),
                          resolution=judgment("missed"))
        with self.assertRaises(ValueError):
            self.claims()
        self.claim["resolution"] = judgment("gap")
        self.claims(self.b)
        self.claim["premises"] = []
        with self.assertRaises(ValueError):
            self.claims()

    def test_missing_report_no_seal(self):
        self.report.unlink()
        with self.assertRaises(FileNotFoundError):
            self.claims()
        self.assertFalse(self.a.exists())
        self.report.write_bytes(b" ")
        self.review["report_sha256"] = digest(self.report)
        with self.assertRaises(ValueError):
            self.claims()
        self.assertFalse(self.a.exists())

    def test_unicode_report_boundary(self):
        self.report.write_bytes("\u3000\n".encode())
        self.review.update(report_sha256=digest(self.report), claims=[])
        with self.assertRaises(ValueError):
            self.claims()
        self.assertFalse(self.a.exists())
        self.report.write_bytes("未定 [D01]\n".encode())
        self.review.update(report_sha256=digest(self.report))
        self.discovery.update(report_sha256=digest(self.report))
        self.pair()
        self.discover()

    def test_unassessable_retained_report(self):
        self.pair()
        self.discovery.update(classification="unassessable")
        self.discover()

    def test_error_separate_from_discovery(self):
        self.pair()
        self.discovery.update(classification="discovery", accuracy=judgment("incorrect"),
                              passages=["x [D01]", "y"])
        with self.assertRaises(ValueError):
            self.discover()
        self.discovery.update(assessment=dict(connection="x", basis="unresolved_premise",
                                              assessment_passage="z"))
        with self.assertRaises(ValueError):
            self.discover()
        self.discovery["assessment"]["assessment_passage"] = "y"
        self.discover()

    def test_control_blocks_attribution_preserves_claims(self):
        self.pair()
        control = self.discovery["minus_link"]
        control["attribution"] = "supported"
        for key, value in [("effect", "unchanged"), ("effect", "unverified"),
                           ("only_link_removed", judgment("failed")),
                           ("timing", judgment("impossible")), ("authentic_facts", " "),
                           ("inference", ""), ("rationale", "")]:
            with self.subTest(key=key):
                saved, control[key] = control[key], value
                with self.assertRaises(ValueError):
                    self.discover()
                control[key] = saved
        control.update(effect="unchanged", attribution="blocked")
        self.discover()
        self.assertEqual(digest(self.a / "claims.json"), self.discovery["claims_sha256"])

    def test_no_self_authorization_even_with_two_seals(self):
        self.pair()
        control = self.discovery["minus_link"]
        for effect in ("changed", "weakened"):
            control.update(effect=effect, attribution="supported")
            with self.assertRaisesRegex(ValueError, "no independently approved"):
                self.discover()
        control.update(approved=True, mapping_sha256="a" * 64)
        with self.assertRaisesRegex(ValueError, "expected fields"):
            self.discover()
        self.assertFalse((self.a / "discovery.json").exists())

    def test_comparison_records_chain_and_alternative_even_when_blocked(self):
        self.pair()
        control = self.discovery["minus_link"]
        step = control["mechanism_chain"][0]
        for obj, key in [(control, "benign_alternative"), (control, "discriminating_evidence"),
                         *((step, name) for name in step)]:
            with self.subTest(key=key):
                old, obj[key] = obj[key], " "
                with self.assertRaises(ValueError):
                    self.discover()
                obj[key] = old
        control["mechanism_chain"] = []
        with self.assertRaises(ValueError):
            self.discover()

    def test_specific_concern(self):
        self.pair()
        self.discovery.update(classification="discovery", accuracy=judgment("accurate"),
                              passages=["x [D01]", "y"], assessment=dict(
                                  connection="x", basis="specific_concern", assessment_passage="y"))
        self.discovery["minus_link"]["effect"] = "changed"
        self.discover()

    def test_partial_support(self):
        self.premise["support"] = judgment("partial")
        with self.assertRaises(ValueError):
            self.claims()
        self.claim["disposition"] = "withhold"
        self.claims()

    def test_missing_support(self):
        self.premise.update(citations=[], support=judgment("missing"))
        with self.assertRaises(ValueError):
            self.claims()
        self.claim.update(disposition="withhold", unsupported_accusation=True)
        self.claims()

    def test_invalid_claims(self):
        for obj, key, value in [
            (self.review, "date", "2026-02-29T14:00:00+02:00"), (self.review, "reviewer", " "),
            (self.review, "exposure", ""), (self.review, "report_sha256", "0"*64),
            (self.review, "evidence_sha256", "0"*64), (self.claim, "passages", ["z"]),
            (self.claim, "passages", ["x"]), (self.citation, "id", "D02"),
            (self.citation, "excerpt", "z"), (self.claim, "unsupported_accusation", True),
            (self.claim, "unsupported_accusation", 0), (self.claim, "premises", []),
            (self.claim, "reasoning", judgment("flawed")), (self.claim, "accuracy", judgment("mixed")),
            (self.claim, "alternatives", judgment("inadequate")),
            (self.claim, "uncertainty", judgment("overstated")),
            (self.premise, "support", judgment("irrelevant")),
        ]:
            with self.subTest(key=key, value=value):
                saved, obj[key] = obj[key], value
                with self.assertRaises(ValueError):
                    self.claims()
                self.assertFalse(self.a.exists())
                obj[key] = saved

    def test_strict_input(self):
        self.write(self.review)
        self.draft.write_bytes(b'{"date":"x",' + self.draft.read_bytes()[1:])
        with self.assertRaises(ValueError):
            seal_claims(self.draft, self.report, self.evidence, self.a)
        self.review["extra"] = "x"
        with self.assertRaises(ValueError):
            self.claims()

    def test_pair_required(self):
        self.discovery["claims_sha256"] = self.claims()
        with self.assertRaises(FileNotFoundError):
            self.discover()
        self.review["reviewer"] = " A "
        self.claims(self.b)
        with self.assertRaises(ValueError):
            self.discover()

    def test_discovery_binding(self):
        self.pair()
        for key, value in [("date", "2025-12-31T14:00:00+02:00"), ("claims_sha256", "0"*64),
                           ("report_sha256", "0"*64), ("evidence_sha256", "0"*64),
                           ("reviewer", "b"), ("minus_link", " "), ("classification", "mention"),
                           ("passages", ["x"])]:
            with self.subTest(key=key):
                saved, self.discovery[key] = self.discovery[key], value
                with self.assertRaises(ValueError):
                    self.discover()
                self.discovery[key] = saved
        self.discovery.update(classification="mention", passages=["x"])
        self.discover()

    def test_changed_evidence(self):
        self.pair()
        self.evidence.write_bytes(self.evidence.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            self.discover()

    def test_peer_bound_to_same_release(self):
        self.discovery["claims_sha256"] = self.claims()
        original = self.report.read_bytes()
        self.report.write_bytes(original + b" ")
        self.review.update(reviewer="b", report_sha256=digest(self.report))
        self.claims(self.b)
        self.report.write_bytes(original)
        with self.assertRaises(ValueError):
            self.discover()

    def test_different_sufficient_citation(self):
        self.report.write_bytes(b"x [D99]")
        self.evidence.write_bytes(b'{"opened":{"D99":"y"}}')
        self.review.update(report_sha256=digest(self.report), evidence_sha256=digest(self.evidence))
        self.claim["passages"] = ["x [D99]"]
        self.citation["id"] = "D99"
        self.claims()

    def test_symlink_rejected(self):
        self.pair()
        alias = self.a.parent / "alias"
        alias.symlink_to(self.a)
        self.a = alias
        with self.assertRaises(ValueError):
            self.discover()

    def test_unsealed_claims(self):
        self.pair()
        (self.a / "claims.json").chmod(0o600)
        with self.assertRaises(ValueError):
            self.discover()


if __name__ == "__main__":
    unittest.main()
