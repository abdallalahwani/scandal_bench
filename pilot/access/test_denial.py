"""Verify unbound requests fail before any case data is used."""
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from pilot.access import read


class DenialTests(unittest.TestCase):
    def assert_blocked(self):
        with patch.object(read, "HTTPConnection") as conn, \
                patch.object(Path, "read_bytes") as load, \
                patch.object(sys, "stdout") as out, patch.object(sys, "stderr") as err:
            for method, args in (
                (read.directory, (None,)),
                (read.search_output, (None, None)),
                (read.request, ("D01", "alternate.invalid", 1)),
                (read.read, ("D01",)),
            ):
                with self.subTest(method=method.__name__), self.assertRaises(PermissionError):
                    method(*args)
            for args in (["D01"], ["--search", "A"]):
                with patch.object(sys, "argv", ["read.py", *args]), self.assertRaises(PermissionError):
                    read.main()
            for mock in (conn, load, out, err):
                self.assertEqual(mock.mock_calls, [])

    def test_unbound_or_missing_authority(self):
        self.assert_blocked()
        with patch.dict(sys.modules, {"pilot.release": None}):
            self.assert_blocked()

    def test_no_caller_approval_or_fallback(self):
        for decision in (True, None, PermissionError("stale"), PermissionError("mismatch"),
                         PermissionError("consumed")):
            gate = ModuleType("pilot.release")
            gate.require_current = Mock(side_effect=[decision] * 6)
            with patch.dict(sys.modules, {"pilot.release": gate}):
                self.assert_blocked()
            self.assertEqual(gate.require_current.call_count, 6)
            for call in gate.require_current.call_args_list:
                self.assertEqual((call.args, call.kwargs), (("access",), {}))

    def test_detached_reader_ignores_neighbor_policy_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            script = app / "read.py"
            script.write_bytes(Path(read.__file__).read_bytes())
            (app / "index.json").write_bytes(b'{"documents":[]}')
            (app / "pilot").mkdir()
            (app / "pilot" / "__init__.py").write_text('raise AssertionError("untrusted import")')
            for dependency in ("http", "json", "pathlib", "urllib"):
                (app / (dependency + ".py")).write_text(
                    'open("activated", "w").close()\nraise AssertionError("neighbor imported")\n'
                )
            (app / "approval.json").write_bytes(b'{"approved":true}')
            for args in (["--search", "A"], ["D01"], []):
                run = subprocess.run([sys.executable, "-B", "-S", str(script), *args],
                                     cwd=app, timeout=5, capture_output=True)
                self.assertEqual((run.returncode, run.stdout, run.stderr),
                                 (1, b"", b"Access unavailable\n"))
                self.assertFalse((app / "activated").exists())
