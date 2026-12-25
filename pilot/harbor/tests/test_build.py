"""Integrated loader contract using opaque tokens, never case material."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pilot.harbor.build import load_pair


@unittest.skipUnless((Path(__file__).resolve().parents[2] / "data/verify.py").exists(),
                     "Data verifier required in temporary assembly")
class Loader(unittest.TestCase):
    def setUp(self):
        # Scope historical mechanics to this test's opaque fixtures.
        self.enterContext(patch("pilot.harbor.authority.deny_unbound"))
        # Only the exact frozen source is accepted by Data. Isolate loader
        # behavior on opaque tokens, and separately exercise real authentication.
        stub = patch("pilot.data.verify.verify")
        self.verify = stub.start()
        self.addCleanup(stub.stop)
        keys = patch("pilot.data.freeze.supplier_keys", return_value={"A": "A", "C": "C"})
        self.keys = keys.start()
        self.addCleanup(keys.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.originals = self.root / "originals"
        self.originals.mkdir()
        raw = self.originals / "tokens"
        parties = [dict(id=k, identifier=dict(scheme="test", id=k)) for k in "AC"]
        raw.write_bytes(json.dumps({"releases": [{"parties": parties}], "value": "A"}).encode())
        raw.chmod(0o400)
        self.pins = {}
        self.pin = dict(source_id="s", quotes=["A"], locator="/value")
        source = dict(id="s", file="tokens", format="json", url="https://example.invalid/token",
                      published="2000-01-01", retrieved_at="2000-01-02T00:00:00Z",
                      bytes=raw.stat().st_size, sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
        self.manifest = dict(sources=[source], documents={"D01": self.pin}, rows=[self.pin]*3)
        self.doc = dict(id="D01", title="A", source="raw", body="A")
        self.write("manifest", self.manifest)
        self.write("documents", [self.doc])
        self.write("entities", {k: k for k in "ABCD"})
        self.rows = [dict(source=a, target=b, relation="R", as_of="2000-01-01")
                     for a, b in ("AB", "AD", "CD", "CB")]
        self.write("rows", self.rows[:3])
        self.write("edge", self.rows[-1])

    def write(self, name, value):
        path = self.root / (name + ".json")
        path.write_bytes(json.dumps(value).encode())
        self.pins[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()

    def load(self, **kw):
        return load_pair(data_dir=self.root, originals_dir=self.originals,
                         edge_file=self.root / "edge.json", pins=self.pins, **kw)

    def test_round_trip_and_pin_drift(self):
        pair = self.load()
        self.verify.assert_called_once_with(self.originals, self.root)
        self.assertEqual(pair.restore(), pair.control)
        self.assertEqual({r["source"] for r in pair.index["documents"]}, {"Research simulation"})
        self.pins["documents.json"] = "f"*64
        with self.assertRaisesRegex(ValueError, "Unapproved"):
            self.load()

    def test_slot_and_schema(self):
        self.doc["title"] = "April · Supplier · A"
        self.write("documents", [self.doc])
        with self.assertRaisesRegex(ValueError, "collision"):
            self.load()
        self.doc["title"] = "A"
        self.write("documents", [self.doc])
        self.rows[0]["private"] = "extra"
        self.write("rows", self.rows[:3])
        with self.assertRaises(ValueError):
            self.load()

    def test_disagreement(self):
        self.keys.return_value = {"A": "A", "C": "A"}
        with self.assertRaisesRegex(ValueError, "identity disagreement"):
            self.load()

    def test_original_pin(self):
        self.manifest["sources"][0]["sha256"] = "a"*64
        self.write("manifest", self.manifest)
        with self.assertRaises(ValueError):
            self.load()


class Join(unittest.TestCase):
    def test_exact_scheme_and_value(self):
        from pilot.harbor.build import crosswalk
        key = dict(scheme="X", id="1")
        parties = [dict(id="a", identifier=key),
                   dict(id="b", identifier=dict(scheme="GB-COH", id="2"), additionalIdentifiers=[key]),
                   dict(id="c", identifier=dict(scheme="Y", id="1"))]
        self.assertEqual(crosswalk(parties, set("abc")), {"a":"b", "b":"b", "c":"c"})
        parties[0]["additionalIdentifiers"] = [dict(scheme="GB-COH", id="3")]
        with self.assertRaises(ValueError):
            crosswalk(parties, set("abc"))
