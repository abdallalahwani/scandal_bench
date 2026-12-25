"""Synthetic policy records only. Never execute a package or use a real channel."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pilot import release
from . import host, protocol, preflight, probes, relay, stdio


def pin(label):
    return sha256(label.encode()).hexdigest()


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.m = release._Manifest(**{k: pin(k) for k in release._Manifest.__annotations__})
        self.build = dict(manifest=release._manifest_digest(self.m),
                          inputs=self.m.inputs, code=self.m.code)
        self.grant = release._Launch(self.build["manifest"], pin("assembly"),
                                        pin("runtime"), pin("ceo"), 4102444800, self.directory)
        self.launch = dict(self.build, assembly=self.grant.assembly,
                           runtime_approval=self.grant.runtime_approval, release=self.grant.ceo_release)
        self.policy = release._Policy(self.m, self.build["manifest"], frozenset({"build"}), self.grant)

    def denied(self, stage, **bindings):
        with self.assertRaises(PermissionError):
            release.require_current(stage, **bindings)

    def test_no_authority(self):
        self.assertIsNone(release._CURRENT)
        with patch.dict(os.environ, {"PILOT_RELEASE": self.launch["release"], "PILOT_APPROVED": "1"}):
            for phase in ("build", "package", "freeze", "select", "launch", "legacy",
                          "bridge", "runtime", "service", "access", "unknown", None):
                self.denied(phase)
                self.denied(phase, **self.build)
                self.denied(phase, **self.launch)
                self.denied(phase, approval=self.policy)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_build_only(self):
        with patch.object(release, "_CURRENT", replace(self.policy, launch=None)):
            self.denied("build", **self.build)
            for phase in ("select", "freeze", "package", "launch", "legacy"):
                self.denied(phase, **self.build)
            self.denied("launch", **self.launch)
            self.denied("build", **self.launch)

    def test_unapproved_mapping_or_retired_bytes(self):
        for field in self.m.__annotations__:
            for val in ("", "0"*64, None, "approved"):
                m = replace(self.m, **{field: val})
                with patch.object(release, "_CURRENT", replace(self.policy, manifest=m)):
                    self.denied("build", manifest=release._manifest_digest(m), inputs=m.inputs, code=m.code)
        for retired in release._RETIRED:
            m = replace(self.m, case_id=pin("renamed"), inputs=retired)
            with patch.object(release, "_CURRENT", replace(self.policy, manifest=m)):
                self.denied("build", manifest=release._manifest_digest(m), inputs=retired, code=m.code)
        with patch.object(release, "_CURRENT", self.policy):
            for alias in ("Fenquay", "04f73a", "supplier-0cfdb85c055a", "/tmp/copy", "TLT"):
                self.denied("launch", **self.launch, path=alias)

    def test_substituted_mapping_with_recomputed_caller_digest(self):
        for field in self.m.__annotations__:
            m = replace(self.m, **{field: pin("different")})
            with patch.object(release, "_CURRENT", replace(self.policy, manifest=m)):
                self.denied("build", manifest=release._manifest_digest(m), inputs=m.inputs, code=m.code)
                self.denied("launch", **self.launch)

    def test_changed_or_missing_pin(self):
        with patch.object(release, "_CURRENT", self.policy):
            for phase, expected in (("build", self.build), ("launch", self.launch)):
                for key in expected:
                    missing = expected.copy()
                    del missing[key]
                    self.denied(phase, **missing)
                    self.denied(phase, **{**expected, key: pin("changed")})
            self.denied("launch", **self.launch, approved=True)
            self.denied("bridge", **self.launch)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_matching_caller_metadata_cannot_reserve(self):
        with patch.object(release, "_CURRENT", self.policy):
            self.denied("launch", **self.launch)
            self.denied("build", **self.build)
        self.assertEqual(list(self.directory.iterdir()), [])


class DirectDenialTests(unittest.TestCase):
    def test_no_side_effects(self):
        sentinel = Mock(side_effect=AssertionError("called"))
        old = object.__new__(relay.Relay)
        old_channel = object.__new__(stdio.StdioChannel)
        old_channel._writer = sentinel
        with patch.object(host.subprocess, "Popen", sentinel):
            calls = [
                lambda: host.bridge_callback(sentinel),
                lambda: host.handoff(sentinel, sentinel, release={}, release_digest=pin("old"),
                                     evidence={}, instruction=b"", records={}, reader=sentinel,
                                     open_channel=sentinel),
                lambda: host.local_stdio(sentinel, executable=sentinel, binary_sha256=pin("bin"),
                                         home=sentinel, adapter=sentinel).__enter__(),
                lambda: preflight.prepare(sentinel, b"", {}, pin("old"), sentinel),
                lambda: probes.compare_pair({}, {}, b"", b"", originals={}, pins=sentinel,
                                            edge=(), equivalent_exists=False, reviews={}),
                lambda: protocol.drive(sentinel, sentinel, neutral_cwd="", model="", plan="",
                                       authorization={}),
                lambda: relay.Relay(sentinel, b"", b"", sentinel, sentinel, sentinel,
                                    records={}, approved_sha256=pin("old")),
                old.require_pristine,
                lambda: old.advance("", "", [], guard=lambda: None),
                lambda: stdio.StdioChannel(sentinel, sentinel),
                lambda: old_channel.call("account/read", {}),
                lambda: old_channel.turn({}),
                lambda: old_channel._write({}),
            ]
            for call in calls:
                with self.subTest(call=call), self.assertRaises(PermissionError):
                    call()
        self.assertEqual(sentinel.mock_calls, [])

    def test_retained_callback(self):
        with patch.object(host, "require_current", return_value=None):
            callback = host.bridge_callback(None, instruction=b"")
        with patch.object(host, "handoff") as handoff, self.assertRaises(PermissionError):
            callback(None, b"")
        handoff.assert_not_called()
