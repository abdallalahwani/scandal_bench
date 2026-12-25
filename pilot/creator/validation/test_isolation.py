"""In-process tripwires for synthetic checks, not a process sandbox."""
from contextlib import ExitStack, contextmanager
import os
import socket
import subprocess
import unittest
from unittest.mock import patch

from pilot import release


@contextmanager
def inert():
    if release._CURRENT is not None or release._OPERATIONS:
        raise AssertionError("active release state")
    original = release._OPERATIONS
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(True)
        raise PermissionError("protected operation")

    with ExitStack() as stack:
        for module, name in ((release, "require_current"), (release, "_admit"),
                             (socket, "socket"), (socket, "getaddrinfo"),
                             (os, "system"), (subprocess, "Popen")):
            stack.enter_context(patch.object(module, name, refuse))
        try:
            yield
        finally:
            if attempts:
                raise AssertionError("protected operation attempted")
            if release._CURRENT is not None or release._OPERATIONS is not original or release._OPERATIONS:
                raise AssertionError("changed release state")


class Isolation(unittest.TestCase):
    def test_tripwire_even_when_caught(self):
        for module, name in ((socket, "socket"), (subprocess, "Popen"),
                             (release, "require_current")):
            with self.subTest(name=name):
                before = getattr(module, name)
                with self.assertRaisesRegex(AssertionError, "operation attempted"):
                    with inert():
                        probe = getattr(module, name)
                        self.assertIsNot(probe, before)
                        with self.assertRaises(PermissionError):
                            probe()
                self.assertIs(getattr(module, name), before)

    def test_raw_artifacts_have_no_authority(self):
        self.assertIsNone(release._CURRENT)
        self.assertFalse(release._OPERATIONS)
        for phase in ("select", "freeze", "build", "package", "preflight", "launch"):
            with self.subTest(phase=phase), self.assertRaises(PermissionError):
                release.require_current(phase, manifest="1" * 64, score=1)
