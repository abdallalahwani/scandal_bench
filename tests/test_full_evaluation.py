import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from examples import full_evaluation as full


class FullEvaluationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.checkout = Path(temp.name).resolve() / "fictional checkout"
        for relative in full.EXTERNAL_FILES:
            path = self.checkout / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# fictional fixture\n")
        self.scorer = self.checkout / "scandaleval/scoring.py"
        self.scorer.write_text("""
def score(truth, seen, answer):
    refs = answer["evidence"]
    ok = len(refs) == len(set(refs)) and set(refs) == set(truth["evidence"]) <= seen
    return {"passed": ok, "checks": {"citations": ok}}
""")
        self.tests = self.checkout / "tests/test_scandaleval.py"
        self.make_suite()

    def make_suite(self, count=29, action="pass"):
        checks = sorted(full.SUITES["tests.test_scandaleval"])
        checks = checks[:count] + [f"Extra.test_{i}" for i in range(len(checks), count)]
        self.tests.write_text(f"""
import os, sys, unittest
from pathlib import Path

print("PRIVATE_MARKER")
os.write(2, b"PRIVATE_MARKER")
assert sys.dont_write_bytecode
assert {str(self.checkout)!r} not in sys.path
assert not Path("scandaleval/extra.py").exists()

def check(self):
    {action}

for identity in {checks!r}:
    group, method = identity.split(".")
    if group not in globals():
        globals()[group] = type(group, (unittest.TestCase,), {{"__module__": __name__}})
    setattr(globals()[group], method, check)
""")

    def invoke(self, success=False, checkout=None):
        result = subprocess.run(
            [sys.executable, "-B", str(Path(full.__file__).resolve()), str(checkout or self.checkout)],
            env=dict(os.environ, PYTHONPATH=str(self.checkout), PYTHONDONTWRITEBYTECODE="1"),
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode == 0, success)
        for token in ("PRIVATE_MARKER", str(self.checkout), "Traceback"):
            self.assertNotIn(token, result.stdout + result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_isolation_and_manifest(self):
        extra = self.checkout / "scandaleval/extra.py"
        extra.write_text("raise AssertionError")
        (self.checkout / "scandalgen").mkdir()
        (self.checkout / "scandalgen/__init__.py").write_text("raise AssertionError")
        before = {p: p.read_bytes() for p in self.checkout.rglob("*") if p.is_file()}
        manifest, counts = self.invoke(True)
        self.assertEqual([manifest, counts], self.invoke(True))
        self.assertEqual(manifest["sha256"], {
            name: hashlib.sha256((source / name).read_bytes()).hexdigest()
            for source, files in ((self.checkout, full.EXTERNAL_FILES), (full.LOCAL, full.LOCAL_FILES))
            for name in files
        })
        self.assertEqual({k: v["run"] for k, v in counts["suites"].items()},
                         {"tests.test_scandaleval": 29, "tests.test_citation_visibility": 6})
        self.assertEqual(before, {p: p.read_bytes() for p in self.checkout.rglob("*") if p.is_file()})

    def test_missing_checkout_and_inputs(self):
        self.assertEqual(self.invoke(checkout=self.checkout / "missing"), [])
        for name in ("examples/practice.html", "scandaleval/report.html",
                     "scandaleval/runner.py", "tests/test_scandaleval.py"):
            with self.subTest(name=name):
                path = self.checkout / name
                data = path.read_bytes()
                path.unlink()
                self.assertEqual(self.invoke(), [])
                path.write_bytes(data)
        self.scorer.unlink()
        self.scorer.symlink_to(self.tests)
        self.assertEqual(self.invoke(), [])

    def test_incomplete_suites(self):
        for n in (0, 28, 30):
            with self.subTest(count=n):
                self.make_suite(n)
                self.assertEqual(self.invoke()[1]["suites"]["tests.test_scandaleval"]["run"], n)

    def test_same_count_replacement_fails(self):
        practice = "Generation.test_public_practice_is_a_separate_solved_quartet"
        self.assertIn(practice, self.tests.read_text())
        self.tests.write_text(self.tests.read_text().replace(practice, "Generation.test_other"))
        counts = self.invoke()[1]["suites"]["tests.test_scandaleval"]
        self.assertEqual(counts["run"], 29)
        self.assertFalse(counts["ids_match"])

    def test_unsuccessful_checks_are_private(self):
        for field, action in (("skipped", "self.skipTest('PRIVATE_MARKER')"),
                              ("errors", "raise ValueError('PRIVATE_MARKER')"),
                              ("failures", "self.fail('PRIVATE_MARKER')")):
            with self.subTest(field=field):
                self.make_suite(action=action)
                self.assertEqual(self.invoke()[1]["suites"]["tests.test_scandaleval"][field], 29)

    def test_local_failures_count(self):
        self.scorer.write_text("def score(*args): raise ValueError('PRIVATE_MARKER')")
        self.assertEqual(self.invoke()[1]["suites"]["tests.test_citation_visibility"]["errors"], 6)

    def test_missing_dependency_or_wrong_origin(self):
        for code in ("import missing_fictional_dependency", "__file__ = 'elsewhere.py'"):
            with self.subTest(code=code):
                self.scorer.write_text(code)
                self.assertEqual(len(self.invoke()), 1)
