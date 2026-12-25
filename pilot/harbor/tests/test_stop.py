"""Generic denial probes. Never open a case, create a task or run a service."""
import ast
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from harbor_adapter import audit, check, export
from single_case import run_local
from pilot.harbor import authority, build, overlay, package, runtime, service

try:
    from pilot.harbor import bridge
except ModuleNotFoundError as exc:
    if exc.name != "harbor":
        raise
    bridge = None


class Stop(unittest.TestCase):
    def test_unavailable_authority(self):
        with patch.dict(sys.modules, {"pilot.release": None}):
            for stage in ("build", "package", "runtime", "bridge", "launch", "legacy"):
                self.assertRaises(PermissionError, authority.deny_unbound, stage)

    def test_retired_routes_even_with_permissive_policy(self):
        x = Mock(name="opaque")
        policy = ModuleType("pilot.release")
        policy.require_current = Mock(return_value=True)
        routes = [
            ("build", build.load_pair, (x, x, x, {"approved": True}), {}),
            ("build", overlay.project, (x, x), dict(originals=x, base_sha256=x, edge_sha256=x)),
            ("package", package.package, (x, x, x), dict(instruction=x, reader=x, verifier=x)),
            ("runtime", runtime.trial, (x, x), {}),
            ("runtime", service.main, (), {}),
            ("legacy", export.emit, (x, x), {}),
            ("legacy", export.scenario, (x, x), {}),
            ("legacy", export.timing, (x, x), {}),
            ("legacy", audit.audit, (), {}),
            ("legacy", audit.score, (x, x), {}),
            ("legacy", audit.shortcut, (x, x, x), {}),
            ("legacy", check.main, (), {}),
            ("legacy", check.check_task, (x,), {}),
            ("legacy", run_local._stage, (x, x), {}),
            ("legacy", run_local.trial, (), {}),
            ("legacy", run_local.controls, (x,), {}),
            ("legacy", run_local.main, (), {}),
        ]
        with patch.dict(sys.modules, {"pilot.release": policy}), \
                patch("runpy.run_path", side_effect=AssertionError), \
                patch("subprocess.run", side_effect=AssertionError), \
                patch("socket.socket", side_effect=AssertionError):
            for phase, route, args, kwargs in routes:
                with self.subTest(route=route):
                    policy.require_current.reset_mock()
                    self.assertRaises(PermissionError, route, *args, **kwargs)
                    policy.require_current.assert_called_once_with(phase)
        self.assertEqual(x.mock_calls, [])

    def test_legacy_session_cannot_enter_directly(self):
        policy = ModuleType("pilot.release")
        policy.require_current = Mock(return_value=True)
        with patch.dict(sys.modules, {"pilot.release": policy}), \
                patch("runpy.run_path", side_effect=AssertionError):
            with self.assertRaises(PermissionError), run_local._session(None):
                self.fail("Session entered")
        policy.require_current.assert_called_once_with("legacy")

    def test_direct_verifier_routes(self):
        from pilot.harbor.templates import seal, retain
        x = Mock()
        for policy in (None, Mock()):
            with self.subTest(policy=policy), patch.dict(sys.modules, {"pilot.release": policy}), \
                    patch("socket.socket", side_effect=AssertionError), \
                    patch("subprocess.run", side_effect=AssertionError), \
                    patch("os.open", side_effect=AssertionError), \
                    patch.object(Path, "open", side_effect=AssertionError), \
                    patch.object(Path, "unlink", side_effect=AssertionError):
                self.assertRaises(PermissionError, seal.verify_and_retain, x, x, x)
                self.assertRaises(PermissionError, seal.seal, x)
                self.assertRaises(PermissionError, seal.preserve_failure, x, x, x, x)
                self.assertRaises(PermissionError, retain.retain, x, x, x)
        self.assertEqual(x.mock_calls, [])

    def test_legacy_cli_stops_first(self):
        # Inspect historical dispatch without executing any historical program.
        for module, first in ((export, "deny_unbound"), (audit, "print"),
                              (check, "main"), (run_local, "main")):
            body = ast.parse(Path(module.__file__).read_bytes()).body
            self.assertEqual(ast.unparse(body[1].test), "not __package__")
            self.assertIsInstance(body[1].body[0], ast.Raise)
            guard = body[-1]
            self.assertEqual(ast.unparse(guard.test), "__name__ == '__main__'")
            call = guard.body[0].value
            self.assertEqual(call.func.id, first)
            if module is export:
                self.assertEqual(call.args[0].value, "legacy")
            if module is audit:
                self.assertEqual(call.args[0].args[0].func.id, "audit")

    def test_detached_templates_are_inert(self):
        root = Path(__file__).resolve().parents[3]
        legacy = root / "harbor_adapter/template"
        current = root / "pilot/harbor/templates"
        for path in (legacy/"environment/archive/serve.py", legacy/"environment/read.py",
                     legacy/"solution/solve.py", legacy/"tests/check.py"):
            body = ast.parse(path.read_bytes()).body
            self.assertIsInstance(body[1 if isinstance(body[0], ast.Expr) else 0], ast.Raise)
        for path in (legacy/"environment/Dockerfile", legacy/"environment/archive/Dockerfile",
                     current/"archive.Dockerfile", current/"public.Dockerfile"):
            self.assertFalse(any(line.strip() and not line.startswith("#")
                                 for line in path.read_text().splitlines()))
        for path in (legacy/"solution/solve.sh", legacy/"tests/test.sh", current/"test.sh"):
            self.assertEqual(path.read_text().splitlines()[3], "exit 1")


@unittest.skipIf(bridge is None, "Requires the installed Harbor library")
class BridgeStop(unittest.IsolatedAsyncioTestCase):
    async def test_unbound_and_stale_bindings(self):
        callback, environment = Mock(), Mock()
        agent = bridge.RelayAgent.__new__(bridge.RelayAgent)
        stale = (callback, Mock())
        with patch.object(bridge, "_callback", stale), patch.object(bridge, "_bound", False), \
                patch("tempfile.mkdtemp", side_effect=AssertionError):
            self.assertRaises(PermissionError, bridge.bind, callback)
            self.assertRaises(PermissionError, bridge._receive, None, environment, "D01")
            for coro in (agent.setup(environment), agent.run("", environment, None),
                         agent._transfer(environment, callback, "", stale[1]),
                         bridge._exec(environment, "")):
                with self.assertRaises(PermissionError):
                    await coro
            self.assertIs(bridge._callback, stale)
            self.assertFalse(bridge._bound)
        self.assertEqual(callback.mock_calls + environment.mock_calls + stale[1].mock_calls, [])
