"""Offline denial probes for the retired validation source entry points."""

import builtins
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


MESSAGE = "retired validation source"
MODULE = "pilot.validation.source"
ROOT = Path(__file__).resolve().parents[2]


class Untouchable:
    def __getattribute__(self, name):
        raise AssertionError("input accessed")

    def fail(self, *args, **kwargs):
        raise AssertionError("input used")

    __fspath__ = __str__ = __repr__ = __bool__ = __iter__ = fail
    __getitem__ = __len__ = __eq__ = __hash__ = fail


class RetiredSourceTests(unittest.TestCase):
    def test_audit_denies_before_imports_or_inputs(self):
        from pilot.validation import source

        args = tuple(Untouchable() for _ in range(4))
        with patch.object(builtins, "__import__", side_effect=AssertionError("import")) as imports:
            with self.assertRaises(PermissionError) as denied:
                source.audit(*args)
        imports.assert_not_called()
        self.assertEqual(denied.exception.args, (MESSAGE,))

    def test_cli_denies_before_parsing(self):
        for args in ([], ["--help"], ["--invalid-option"], ["absent-a", "absent-b",
                                                             "absent-c", "absent-d"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", MODULE, *args], cwd=ROOT,
                    capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
                )
                self.assertGreater(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, MESSAGE + "\n")

    def test_loopback_and_direct_scripts(self):
        from pilot.validation import loopback

        with self.assertRaisesRegex(PermissionError, "^retired validation loopback$"):
            loopback.probe()
        for route in ("source", "loopback"):
            for argv in (["-m", "pilot.validation." + route],
                         ["-I", str(ROOT / "pilot" / "validation" / (route + ".py"))]):
                with self.subTest(argv=argv):
                    result = subprocess.run(
                        [sys.executable, "-B", "-S", *argv, "--help"], cwd=ROOT,
                        capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr, f"retired validation {route}\n")

    def test_historical_helpers_do_not_touch_supplied_inputs(self):
        from pilot.validation import source

        routes = {'_historical_checks': 4, 'excerpts': 4, 'audit_pair': 6, 'crosswalk': 1, 'audit_source': 1, 'investigate': 1, 'memberships': 2}
        for name, arity in routes.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(PermissionError, "^retired validation source$"):
                    getattr(source, name)(*([Untouchable()] * arity))
