"""Run the two offline evaluation suites against a trusted local checkout."""

import argparse
import hashlib
import importlib
import json
from pathlib import Path
import site
import subprocess
import sys
import tempfile
import unittest

LOCAL = Path(__file__).resolve().parents[1]
EXTERNAL_FILES = (
    *(f"scandaleval/{name}.py" for name in (
        "__init__", "__main__", "agents", "corpus", "evaluate", "metrics",
        "protocol", "report", "runner", "scoring", "study",
    )),
    "scandaleval/report.html", "tests/test_scandaleval.py",
    "examples/practice.py", "examples/practice.html",
)
LOCAL_FILES = (
    "tests/__init__.py", "tests/test_citation_visibility.py", "examples/__init__.py",
    "data/demo.json",
    *(f"scandalgen/{name}.py" for name in (
        "__init__", "api", "bulk", "demo", "engine", "facts", "graph", "model",
        "planner", "support", "verify",
    )),
    *(f"scandalgen/specs/{name}.json" for name in ("cash", "group", "inventory", "receivables")),
)
# Pin identities so a replacement cannot hide a removed check.
SUITES = {
    "tests.test_scandaleval": {
        "Generation.test_reproducible_without_rewriting_snapshot",
        "Generation.test_varied_amounts_pivots_and_directions",
        "Generation.test_quartets_share_claim_order_and_uncertainty",
        "Generation.test_reference_calculation",
        "Generation.test_each_register_has_identical_missingness",
        "Generation.test_drafts_cannot_change_truth",
        "Generation.test_public_practice_is_a_separate_solved_quartet",
        "Generation.test_bad_sizes",
        "ReaderTests.test_blinded_start_and_read",
        "ReaderTests.test_pagination_and_malformed_calls",
        "ReaderTests.test_read_requires_discovery_and_returns_copy",
        "ReaderTests.test_parse_line_limits",
        "ReaderTests.test_json_lines_error_is_charged",
        "ReaderTests.test_oversized_or_exhausted_session_ends",
        "ReaderTests.test_agent_only_sees_copy_of_prefetched_evidence",
        "Grading.test_every_control_and_condition",
        "Grading.test_unread_and_overinclusive_evidence_fails",
        "Grading.test_strict_submission",
        "Grading.test_approval_on_lock_is_inclusive",
        "Grading.test_no_submission_is_not_correct_abstention",
        "Grading.test_false_flags_and_matched_sets",
        "Grading.test_indexed_search_pages_of_working_returns",
        "StudyTests.test_reproduce_and_refuse_overwrite",
        "StudyTests.test_reject_changed_case_and_extra_rows",
        "StudyTests.test_reject_modified_grades",
        "StudyTests.test_play_and_regrade",
        "StudyTests.test_custom_agent_replays_without_recalling_policy",
        "StudyTests.test_budget_override_and_no_answer",
        "StudyTests.test_invalid_settings_no_directory",
    },
    "tests.test_citation_visibility": {
        "CitationVisibilityTests.test_exact_seen",
        "CitationVisibilityTests.test_reordered_seen",
        "CitationVisibilityTests.test_exact_with_one_unseen",
        "CitationVisibilityTests.test_duplicate_seen_preserves_required_set",
        "CitationVisibilityTests.test_missing_seen",
        "CitationVisibilityTests.test_extra_seen",
    },
}


def stage(external, root):
    manifest = {}
    for source, files in ((external, EXTERNAL_FILES), (LOCAL, LOCAL_FILES)):
        for relative in files:
            path = source / relative
            if path.resolve() != path or not path.is_file():
                raise ValueError(relative)
            data = path.read_bytes()
            if not data.strip() and path.suffix != ".py":
                raise ValueError(relative)
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            manifest[relative] = hashlib.sha256(data).hexdigest()
    return manifest


def check_origins(root):
    for relative in (*EXTERNAL_FILES, *LOCAL_FILES):
        if relative.endswith(".py"):
            name = relative[:-3].replace("/", ".").removesuffix(".__init__")
            module = importlib.import_module(name)
            if any(Path(p).resolve() != root / relative
                   for p in (module.__file__, module.__spec__.origin)):
                raise ImportError(name)


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


class EvaluationResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.started = set()

    def startTest(self, test):
        super().startTest(test)
        self.started.add(test.id())


def worker():
    # -I -S excludes PYTHONPATH, user site, editable installs and .pth hooks.
    # Before Python 3.14, -S also hides the venv prefix from sys.prefix.
    root = Path.cwd()
    prefix = Path(sys.executable).parent.parent
    sys.path.insert(0, str(root))
    if not (prefix / "pyvenv.cfg").is_file():
        prefix = sys.prefix
    sys.path.extend(site.getsitepackages([str(prefix)]))
    check_origins(root)
    counts = {}
    complete = True
    for name, checks in SUITES.items():
        required = {f"{name}.{check}" for check in checks}
        expected = len(required)
        suite = unittest.TestLoader().loadTestsFromModule(sys.modules[name])
        ids = {test.id() for test in cases(suite) if type(test).__module__ == name}
        discovered = suite.countTestCases()
        result = EvaluationResult()
        suite.run(result)
        ids_match = ids == result.started == required
        counts[name] = dict(
            ids_match=ids_match,
            expected=expected, discovered=discovered, run=result.testsRun,
            skipped=len(result.skipped), errors=len(result.errors), failures=len(result.failures),
            expected_failures=len(result.expectedFailures),
            unexpected_successes=len(result.unexpectedSuccesses),
        )
        if (not ids_match or discovered != expected or result.testsRun != expected
                or not result.wasSuccessful() or result.skipped or result.expectedFailures):
            complete = False
    check_origins(root)
    Path("counts.json").write_text(json.dumps(counts))
    return 0 if complete else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="trusted external checkout root")
    args = parser.parse_args()
    try:
        # Ignore ambient temp settings, which might point into the checkout.
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory).resolve()
            manifest = stage(args.checkout.resolve(strict=True), root)
            print(json.dumps({"sha256": manifest}, sort_keys=True), flush=True)
            # Suppress even import-time output, tracebacks and low-level writes.
            process = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c",
                 "import runpy, sys; sys.exit(runpy.run_path(sys.argv[1])['worker']())",
                 str(Path(__file__).resolve())],
                cwd=root, env={"TMPDIR": str(root), "PYTHONDONTWRITEBYTECODE": "1"},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            counts = json.loads((root / "counts.json").read_text())
            print(json.dumps({"suites": counts}, sort_keys=True))
            return int(process.returncode != 0 or counts.keys() != SUITES.keys())
    except (OSError, ValueError, RuntimeError):
        print("Evaluation incomplete. Check inputs, dependencies and module origins.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
