"""Isolated host-only checks with inert bytes."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from originals import verify_originals


class VerifyOriginalsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.root = self.parent / "root"
        self.root.mkdir()
        self.file = self.root / "a"
        self.file.write_bytes(b"\x00\xff")
        self.digest = hashlib.sha256(b"\x00\xff").hexdigest()
        self.pins = {"a": self.digest}

    def reject(self, root, pins):
        with self.assertRaises((ValueError, OSError)):
            verify_originals(root, pins)

    def test_nested_and_repeat(self):
        nested = self.root / "b"
        nested.mkdir()
        data = bytes(1024 * 1024) + b"\x01"
        (nested / "c").write_bytes(data)
        self.pins["b/c"] = hashlib.sha256(data).hexdigest()
        for _ in range(2):
            self.assertEqual(verify_originals(self.root, self.pins), 2)
        self.assertEqual((nested / "c").read_bytes(), data)
        (nested / "c").write_bytes(bytes(len(data)))
        self.reject(self.root, self.pins)

    def test_malformed_pins(self):
        for pins in (None, [], list(self.pins.items()), {1: self.digest},
                     {Path("a"): self.digest}):
            with self.subTest(pins=pins):
                self.reject(self.root, pins)
        for digest in (None, 1, self.digest.encode(), self.digest.upper(),
                       self.digest[:-1], self.digest + "\n", "g" * 64):
            with self.subTest(digest=digest):
                self.reject(self.root, {"a": digest})
        self.file.unlink()
        self.reject(self.root, {})

    def test_noncanonical_or_outside(self):
        outside = self.parent / "x"
        outside.write_bytes(self.file.read_bytes())
        for name in ("", ".", "..", "./a", "a/", "b//c", "b/./c", "b/../a",
                     "../x", str(outside), str(self.file), "a\x00", "b\\c", "C:/a"):
            with self.subTest(name=name):
                self.reject(self.root, {name: self.digest})

    def test_inventory(self):
        self.reject(self.root, {"a": self.digest, "b": self.digest})
        (self.root / ".extra").write_bytes(b"")
        self.reject(self.root, self.pins)
        (self.root / ".extra").unlink()
        (self.root / "empty").mkdir()
        self.reject(self.root, self.pins)

    def test_root_components(self):
        link = self.parent / "link"
        link.symlink_to(self.root)
        self.reject(link, self.pins)
        self.reject(link / ".." / "root", self.pins)
        child = self.root / "child"
        child.mkdir()
        self.file.rename(child / "a")
        self.reject(link / "child", self.pins)

    def test_symlink_entries(self):
        target = self.parent / "target"
        target.mkdir()
        self.file.rename(target / "a")
        self.file.symlink_to(target / "a")
        self.reject(self.root, self.pins)
        self.file.unlink()
        self.file.symlink_to(target)
        self.reject(self.root, {"a/a": self.digest})

    def test_hard_links(self):
        os.link(self.file, self.parent / "x")
        self.reject(self.root, self.pins)
        (self.parent / "x").rename(self.root / "b")
        self.reject(self.root, {"a": self.digest, "b": self.digest})

    def test_fifo(self):
        self.file.unlink()
        os.mkfifo(self.file)
        self.reject(self.root, self.pins)
