"""Negative checks only. No fixtures, services, staging or subprocesses."""

from contextlib import ExitStack
import unittest
from unittest.mock import Mock, patch

from pilot.harbor import authority, runtime, service


class StopServiceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.token = Mock(name="opaque")
        self.effects = [self.token]
        for owner, name in (
            (service.signal, "signal"),
            (service.socket, "socket"),
            (service.threading, "Thread"),
            (service.http.client, "HTTPConnection"),
            (service.Path, "open"),
            (service.Path, "read_bytes"),
            (service.Path, "write_bytes"),
            (service.Path, "chmod"),
            (service.Path, "touch"),
            (runtime, "TemporaryDirectory"),
            (runtime, "exec"),
        ):
            effect = stack.enter_context(patch.object(owner, name, create=True))
            effect.side_effect = AssertionError("Unexpected side effect")
            self.effects.append(effect)

    def tearDown(self):
        for effect in self.effects:
            self.assertEqual(effect.mock_calls, [])

    def test_standalone_entry_and_seal(self):
        x = self.token
        self.assertRaises(PermissionError, service.main)
        self.assertRaises(PermissionError, service.run_archive, x, x, x, x, x)
        self.assertRaises(PermissionError, service._wait_for_seal, x, x)

    def test_direct_construction_and_serve_call(self):
        x = self.token
        self.assertRaises(PermissionError, service.serve, x, x)
        self.assertRaises(PermissionError, service.Archive, x, x)
        self.assertRaises(PermissionError, service.SerialServer, x, x, x)
        self.assertRaises(PermissionError, service.Proxy, x, x)
        self.assertRaises(PermissionError, service.Handler, x, x, x)

    def test_unbound_operations(self):
        x = self.token
        self.assertRaises(PermissionError, service.Archive.open, x, x)
        self.assertRaises(PermissionError, service.Archive._save, x)
        self.assertRaises(PermissionError, service.Proxy.fetch, x, x, x)
        self.assertRaises(PermissionError, service.Handler.do_GET, x)
        self.assertRaises(PermissionError, service._append, x, x)

    def test_runtime_blocks_before_validation_or_execution(self):
        x = self.token
        self.assertRaises(PermissionError, runtime.trial, x, x, reader=x, on_close=x)
        self.assertRaises(PermissionError, runtime._stage_reader, x, x, x, x)

    def test_shared_admission_return_cannot_revive_routes(self):
        with patch.object(authority, "deny_unbound", return_value=None) as gate:
            self.assertRaises(PermissionError, runtime.trial, self.token, self.token)
            gate.assert_called_once_with("runtime")
            gate.reset_mock()
            self.assertRaises(PermissionError, service.main)
            gate.assert_called_once_with("runtime")

    def test_detached_service_has_no_authority(self):
        with patch.multiple(service, __package__="", __spec__=None):
            with self.assertRaisesRegex(PermissionError, "authority unavailable"):
                service.main()
