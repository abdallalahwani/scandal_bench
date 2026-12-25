"""Offline refusal checks. Never supply case data or usable server arguments."""

import ast
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
import subprocess
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from investigation import baselines, cases, server
from single_case.interface import __main__ as interface


ROOT = Path(__file__).resolve().parents[1]
COMMANDS = (
    ("investigation.cases", cases),
    ("investigation.baselines", baselines),
    ("investigation.server", server),
    ("single_case.interface", interface),
    ("single_case.interface.__main__", interface),
)


class DisabledPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_template = False
        self.policies = []
        self.live_text = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "meta" and fields.get("http-equiv", "").lower() == "content-security-policy":
            self.policies.append(fields.get("content"))
        if tag == "template":
            self.in_template = True
        if tag == "script" and (not self.in_template or attrs != [("type", "text/plain")]):
            raise AssertionError("Script must be inert inside a template")
        if any(key.startswith("on") or (value or "").strip().lower().startswith("javascript:")
               for key, value in attrs):
            raise AssertionError("Executable HTML attribute")

    def handle_endtag(self, tag):
        if tag == "template":
            self.in_template = False

    def handle_data(self, data):
        if not self.in_template:
            self.live_text.append(data)


class RetirementTests(unittest.TestCase):
    def assert_retired(self, function, *args):
        out, err = StringIO(), StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(err))
            stack.enter_context(patch.object(sys, "argv", ["disabled"]))
            blocked = []
            for target in (
                "socket.socket", "socket.create_connection",
                "webbrowser.open", "webbrowser.open_new", "webbrowser.open_new_tab",
                "builtins.open", "io.open", "os.open", "os.replace",
                "os.mkdir", "subprocess.Popen",
            ):
                blocked.append(stack.enter_context(
                    patch(target, side_effect=AssertionError(target))
                ))
            with self.assertRaisesRegex(PermissionError, "(?i)retired"):
                function(*args)
            for operation in blocked:
                operation.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")

    def test_generation_and_solvers(self):
        self.assert_retired(cases.build, "disabled")
        for solver in (baselines.run, baselines.reference, baselines.negative_control):
            with self.subTest(solver=solver.__name__):
                self.assert_retired(solver, {}, [], None)

    def test_desks(self):
        dummy = object()
        self.assert_retired(server.Desk)
        self.assert_retired(interface.Desk, dummy, dummy)
        self.assert_retired(server.Desk.start, dummy, None)
        self.assert_retired(server.Desk.act, dummy, None, "/", {})
        self.assert_retired(interface.Desk.request, dummy, "/", {})

    def test_handler_construction_denied_before_stream_setup(self):
        for module in (server, interface):
            with self.subTest(module=module.__name__), patch.object(
                module.BaseHTTPRequestHandler, "__init__", side_effect=AssertionError
            ) as initialize:
                self.assert_retired(module.Handler, object(), object(), object())
                initialize.assert_not_called()

    def test_handlers(self):
        for module in (server, interface):
            for body in (b"", {}):
                with self.subTest(module=module.__name__, reply=type(body).__name__):
                    self.assert_retired(module.Handler.reply, object(), 200, body)
            for name in ("do_GET", "do_POST"):
                with self.subTest(module=module.__name__, method=name):
                    self.assert_retired(getattr(module.Handler, name), object())

    def test_legacy_gate_rejects_apparent_success(self):
        from investigation.retired import deny_legacy

        release = ModuleType("pilot.release")
        release.require_current = Mock(return_value=True)
        with patch.dict(sys.modules, {"pilot.release": release}):
            self.assert_retired(deny_legacy)
        release.require_current.assert_called_once_with("legacy")

    def test_entrypoints(self):
        for name, module in COMMANDS:
            with self.subTest(command=name):
                # Verify the direct refusal under mocks before trying module mode.
                if module is not cases:
                    self.assert_retired(module.main)
                tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
                expected = ast.parse(
                    'if __name__ == "__main__":\n'
                    '    if __package__:\n'
                    '        try:\n'
                    '            from investigation.retired import deny_legacy\n'
                    '            deny_legacy()\n'
                    '        except (ImportError, PermissionError):\n'
                    '            pass\n'
                    '    raise SystemExit("This exercise is permanently retired.")'
                )
                first = 1 if ast.get_docstring(tree) is not None else 0
                self.assertEqual(ast.dump(tree.body[first]), ast.dump(expected.body[0]))
                for args in (("-m", name), ("-I", module.__file__)):
                    with self.subTest(mode=args[0]):
                        result = subprocess.run(
                            [sys.executable, "-B", "-S", *args],
                            cwd=ROOT, capture_output=True, text=True, timeout=5,
                        )
                        self.assertGreater(result.returncode, 0)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(result.stderr, "This exercise is permanently retired.\n")

    def test_static_pages_disabled(self):
        for folder in ("investigation", "single_case/interface"):
            with self.subTest(folder=folder):
                html = (ROOT / folder / "index.html").read_text(encoding="utf-8")
                page = DisabledPage()
                page.feed(html)
                page.close()
                self.assertFalse(page.in_template)
                self.assertTrue(any("retired" in text.lower() for text in page.live_text))
                self.assertEqual(page.policies, [
                    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
                ])


if __name__ == "__main__":
    unittest.main()
