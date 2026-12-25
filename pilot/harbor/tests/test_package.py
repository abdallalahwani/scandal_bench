import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pilot.harbor.package import package
from pilot.harbor.templates.retain import retain


class Package(unittest.TestCase):
    def setUp(self):
        # Scope historical mechanics to this test's opaque fixtures.
        self.enterContext(patch("pilot.harbor.authority.deny_unbound"))
        self.enterContext(patch("pilot.harbor.templates.seal._require_authority"))
        self.enterContext(patch("pilot.harbor.templates.retain._require_authority"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = {"documents": [{"id": "D01", "title": "A", "source": "B"}]}
        self.reader = self.root / "client"
        self.reader.write_bytes(b"# reader")
        self.verifier = self.root / "checker"
        self.verifier.write_bytes(b"# private")

    def build(self, instruction="Research simulation"):
        return package(self.root / "task", self.index, {"D01": "opaque"},
                       instruction=instruction, reader=self.reader, verifier=self.verifier)

    def test_contexts(self):
        task = self.build()
        public = task / "environment/public"
        private = task / "environment/archive"
        self.assertEqual({f.name for f in public.iterdir()}, {"index.json", "read.py", "Dockerfile"})
        self.assertEqual({f.name for f in private.iterdir()}, {"records.json", "service.py", "Dockerfile"})
        self.assertEqual((public / "read.py").read_bytes(), self.reader.read_bytes())
        self.assertEqual(json.loads((public / "index.json").read_bytes()), self.index)
        self.assertEqual((task / "tests/check.py").read_bytes(), self.verifier.read_bytes())
        self.assertFalse((task / "solution").exists())
        with self.assertRaises(FileExistsError):
            self.build()

    def test_input_boundary(self):
        with self.assertRaises(ValueError):
            self.build("Investigation")
        self.index["documents"][0]["origin"] = "private"
        with self.assertRaises(ValueError):
            self.build()

    def test_retention(self):
        logs = self.root / "logs"
        logs.mkdir()
        note = b"abc\n"
        (logs / "checks.json").write_text(json.dumps({"report_sha256": hashlib.sha256(note).hexdigest()}))
        (self.root / "report.md").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "changed"):
            retain(self.root, self.root, logs)
        (self.root / "report.md").write_bytes(note)
        for path in (self.root, logs):
            (path / "state.json").write_bytes(b'{"actions":[]}')
        (self.root / "receipts.jsonl").write_bytes(b"")
        retain(self.root, self.root, logs)
        self.assertEqual((logs / "report.md").read_bytes(), note)

    def test_failure_not_a_score(self):
        logs = self.root / "logs"
        logs.mkdir()
        (logs / "checks.json").write_bytes(b'{"report_sha256":null}')
        (self.root / "errors.jsonl").touch()
        with self.assertRaisesRegex(ValueError, "Archive failure"):
            retain(self.root, self.root, logs)

    def test_failed_seal_retains_evidence(self):
        from pilot.harbor.templates.seal import verify_and_retain
        logs = self.root / "logs"
        logs.mkdir()
        (logs / "reward.txt").write_bytes(b"1")
        (self.root / "errors.jsonl").write_bytes(b"failure\n")
        (self.root / "report.md").write_bytes(b"note")
        with self.assertRaises(OSError):
            verify_and_retain(self.root, self.root, logs)
        self.assertEqual((logs / "failed-report.md").read_bytes(), b"note")
        self.assertFalse((logs / "reward.txt").exists())
        self.assertEqual((logs / "failed-errors.jsonl").read_bytes(), b"failure\n")

    def test_verifier_and_receipt_failure(self):
        from pilot.harbor.templates.seal import verify_and_retain
        for stage in ("check.py", "retain.py"):
            logs = self.root / stage
            logs.mkdir()
            (logs / "reward.txt").write_bytes(b"1")
            (logs / "checks.json").write_bytes(b'{"report_sha256":null}')
            (self.root / "report.md").write_bytes(b"original")
            for path in (self.root, logs):
                (path / "state.json").write_bytes(b'{"actions":[]}')
            (self.root / "receipts.jsonl").write_bytes(b"broken")

            def invoke(cmd, check):
                if cmd[-1].endswith("retain.py"):
                    retain(self.root, self.root, logs)
                elif stage == "check.py":
                    raise ValueError("failed verifier")

            with patch("pilot.harbor.templates.seal.seal"), patch("subprocess.run", invoke):
                with self.assertRaises(ValueError):
                    verify_and_retain(self.root, self.root, logs)
            self.assertEqual((logs / "failure.txt").read_text().strip(), stage)
            self.assertFalse((logs / "reward.txt").exists())
            self.assertEqual((logs / "failed-report.md").read_bytes(), b"original")
            self.assertEqual((logs / "failed-receipts.jsonl").read_bytes(), b"broken")
