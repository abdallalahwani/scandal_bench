"""Offline mechanical tests. No corpus, service, or investigator."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from pilot.evaluation import verify


def event(key, left, status=200, repeat=False):
    return dict(id=key, status=status, remaining=left, repeat=repeat,
                response_sha256="a" * 64)


class Mechanics(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.report = root / "report.md"
        self.root = root
        self.attempt = 0
        self.state = root / "state.json"
        self.index = root / "index.json"
        self.ids = [f"D{i}" for i in range(100, 113)]
        self.index.write_text(json.dumps(dict(documents=[
            dict(id=k, title="T", source="S") for k in self.ids])))
        self.order = self.ids[:12][::-1]
        self.events = [event(k, 11-i) for i, k in enumerate(self.order)]
        self.events += [event("D01", 0, 404), event("D112", 0, 409),
                        event("D100", 0, repeat=True)]
        self.snapshot = dict(seen=sorted(self.order), order=self.order, actions=self.events)
        self.save()
        self.report.write_text("未定 [D100][D100]")

    def save(self):
        self.state.write_text(json.dumps(self.snapshot))

    def score(self):
        self.attempt += 1
        self.logs = self.root / f"logs-{self.attempt}"
        return verify.verify(self.report, self.logs, self.state, self.index)

    def test_boundary_free_repeat_and_private_digests(self):
        self.assertEqual(self.score(), 1)
        self.assertEqual((self.logs / "reward.txt").read_text(), "1\n")
        self.assertEqual((self.logs / "state.json").read_bytes(), self.state.read_bytes())
        details = json.loads((self.logs / "checks.json").read_bytes())
        self.assertEqual(details["reads"], 12)
        self.assertEqual(details["first_open_order"], self.order)
        self.assertEqual(details["citations"], ["D100", "D100"])
        for name in ("report", "state", "index"):
            self.assertEqual(details[name + "_sha256"],
                             hashlib.sha256(getattr(self, name).read_bytes()).hexdigest())

    def test_alternative_routes_and_irrelevant_citation_limit(self):
        for text in ("? X [D101]", "Y [D111]", "Cost < 5 [D100] and > 1.",
                     "X [DX / IT] [D110]", "Unrelated [D105]"):
            self.report.write_text(text)
            self.assertEqual(self.score(), 1)

    def test_unopened_unknown_denied_and_missing(self):
        for text in ("", "  ", "\u3000\n", "X", "[D100]", "1. [D100]",
                     "    2) [D100]", "X [D01]", "X [D100] [D112]"):
            self.report.write_text(text)
            self.assertEqual(self.score(), 0)
        self.report.write_bytes(b"X [D100]\xff")
        self.assertEqual(self.score(), 0)
        self.report.unlink()
        self.assertEqual(self.score(), 0)
        self.report.symlink_to(self.state)
        self.assertEqual(self.score(), 0)
        self.report.unlink()
        self.report.symlink_to(self.report)
        self.assertEqual(self.score(), 0)
        self.report.unlink()
        os.mkfifo(self.report)
        self.assertEqual(self.score(), 0)

    def test_numbered_citations_are_not_prose(self):
        for prefix in ("> 1. ", "1.\u00a0", " > > 3)\t", "- 1. ", "1. 2. "):
            for boundary in ("\r", "\r\n", "\n", "\u2028"):
                text = prefix + "[D100]" + boundary + "2. [D101]"
                with self.subTest(prefix=prefix, boundary=boundary):
                    self.assertFalse(verify.evaluate(text, self.order)[0]["text"])
                    self.assertTrue(verify.evaluate(text + " 未定", self.order)[0]["text"])

    def test_invalid_actions_never_leave_success(self):
        for i, field, bad in [(0, "remaining", 12), (1, "status", 200.0),
                              (11, "remaining", False), (12, "status", 409),
                              (13, "status", 200), (14, "remaining", -1),
                              (14, "repeat", 1), (0, "response_sha256", "x")]:
            self.assertEqual(self.score(), 1)
            before = self.events[i][field]
            self.events[i][field] = bad
            self.save()
            with self.assertRaises(ValueError):
                self.score()
            self.assertFalse((self.logs / "reward.txt").exists())
            self.events[i][field] = before
            self.save()

    def test_snapshot_duplicates_order_and_schema(self):
        for raw in ('{"seen":[], "seen":[]}', '{}',
                    json.dumps(dict(self.snapshot, seen=self.order)),
                    json.dumps(dict(self.snapshot, order=sorted(self.order)))):
            self.state.write_text(raw)
            with self.assertRaises(ValueError):
                self.score()
        for field in self.events[0].copy():
            before = self.events[0].pop(field)
            self.save()
            with self.assertRaises(ValueError):
                self.score()
            self.events[0][field] = before

    def test_empty_snapshot_and_unused_budget(self):
        self.snapshot = dict(order=[], seen=[], actions=[])
        self.save()
        self.assertEqual(self.score(), 0)
        self.snapshot = dict(order=["D100"], seen=["D100"],
                             actions=[event("D100", 11)])
        self.save()
        self.assertEqual(self.score(), 1)
        self.report.write_text("X [D100] [D101]")
        self.assertEqual(self.score(), 0)

    def test_missing_snapshot_creates_no_new_reward(self):
        self.assertEqual(self.score(), 1)
        self.state.unlink()
        with self.assertRaises(FileNotFoundError):
            self.score()
        self.assertFalse((self.logs / "reward.txt").exists())

    def test_never_reuse_or_destroy_prior_evidence(self):
        self.score()
        before = {p.name: p.read_bytes() for p in self.logs.iterdir()}
        for logs in (self.logs, self.root / "alias"):
            if logs != self.logs:
                logs.symlink_to(self.logs)
            with self.assertRaises(ValueError):
                verify.verify(self.report, logs, self.state, self.index)
            self.assertEqual(before, {p.name: p.read_bytes() for p in self.logs.iterdir()})
        for name in before:
            dest = self.root / ("occupied-" + name)
            dest.mkdir()
            (dest / name).write_bytes(b"prior")
            with self.assertRaises(ValueError):
                verify.verify(self.report, dest, self.state, self.index)
            self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir()}, {name: b"prior"})

    def test_index_and_alias_fail_closed(self):
        self.score()
        retained = self.logs / "state.json"
        with self.assertRaises(ValueError):
            verify.verify(self.report, self.logs, retained, self.index)
        self.assertEqual(retained.read_bytes(), self.state.read_bytes())
        self.assertEqual((self.logs / "reward.txt").read_bytes(), b"1\n")
        rows = json.loads(self.index.read_bytes())["documents"]
        for index in ({"documents": rows * 2}, {"documents": rows, "brief": "X"}):
            self.index.write_text(json.dumps(index))
            with self.assertRaises(ValueError):
                self.score()
