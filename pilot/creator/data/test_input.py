"""Inert source-shape tests. No public snapshots or discovery imports."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .. import data
from ..schema import Role
from ._register import FIELDS, corporate


def company(raw, alias):
    return dict(id="GB-COH-" + raw, name="Shared", roles=["supplier"],
                identifier=dict(scheme="GB-COH", id=raw),
                additionalIdentifiers=[dict(scheme="GB-PPON", id=alias)])


def page(number, parent):
    values = ("Company number " + number, "Active", parent, "England", "Test date",
              "Shares 75% or more", "Votes 75% or more")
    return "".join(f'<dd id="{k}"><strong>{v}</strong></dd>'
                   for k, v in zip(FIELDS, values, strict=True)).encode()


def package():
    parts = [dict(id="GB-PPON-X", roles=["buyer"], name="Buyer",
                  identifier=dict(scheme="GB-PPON", id="X"))]
    parts.extend(company(f"{i:08}", str(i)) for i in range(1, 4))
    awards, contracts, lots = [], [], []
    for i, group in enumerate(((1, 2), (1, 3), (1,), (1,))):
        key = str(i)
        lots.append(dict(id=key))
        awards.append(dict(id=key, status="active", relatedLots=[key],
                           suppliers=[dict(id=parts[j]["id"]) for j in group]))
        contracts.append(dict(id=key, awardID=key, status="active",
                              dateSigned="2026-02-01T00:00:00Z",
                              period=dict(startDate="2026-03-01T00:00:00Z",
                                          endDate="2027-01-01T00:00:00Z")))
    day = "2026-02-26T12:17:15Z"
    active = dict(id=data.NOTICE, ocid=data.OCID, date=day, buyer=dict(id=parts[0]["id"]),
                  parties=parts, awards=awards, contracts=contracts[::-1],
                  tender=dict(lots=lots, techniques=dict(hasFrameworkAgreement=True)))
    prior = [dict(id=i, ocid=data.OCID)
             for i in ("081006-2025", "080779-2025", "051252-2025", "033122-2025")]
    return dict(releases=[active, *prior], publishedDate=day, version="1.1")


class Input(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.json"
        self.package = package()
        self.active = self.package["releases"][0]

    def store(self, name, content):
        (self.path.parent / name).write_bytes(content)
        return name, len(content), sha256(content).hexdigest()

    def fixture(self):
        source = self.store(self.path.name, json.dumps(self.package).encode())
        pages = tuple((*self.store(str(i), page(f"{i:08}", f"{100+i:08}")), "Test date")
                      for i in range(1, 4))
        return patch.multiple(data, FTS=source, PAGES=pages)

    def test_full_input(self):
        with self.fixture():
            s = data.load(self.path)
            self.assertEqual(s, data.load(self.path))
            self.assertEqual(len(s.nodes), 11)
            kinds = {node.id: node.kind for node in s.nodes}
            observed = {Role(kinds[e.source], e.relation, kinds[e.target]) for e in s.edges}
            self.assertEqual(len(s.roles), 7)
            self.assertEqual(set(s.roles) - observed, {
                Role("parent", "decision_role_at", "buyer"),
                Role("actor", "decision_role_at", "buyer"),
                Role("supplier", "subcontract_to", "supplier")})
            self.assertEqual(Counter(e.relation for e in s.edges), {
                "controls": 3, "framework_supplier_of": 6,
                "framework_buyer_for": 4, "contracted_with": 3})
            self.assertEqual(len({r for e in s.edges for r in e.reads}), 4)
            for edge in s.edges:
                pin = s.provenance[edge.id]
                self.assertIsNone(pin.open_evidence)
                if edge.relation == "controls":
                    self.assertEqual((edge.start, edge.end, edge.published), (s.cutoff,) * 3)
                    self.assertIn("#psc-registration-number-1", pin.locator)
                    self.assertEqual(int(edge.source[-8:]) - int(edge.target[-8:]), 100)
                else:
                    self.assertEqual(edge.reads, (data.NOTICE,))
                    self.assertEqual(edge.published, "2026-02-26")
                    self.assertEqual(pin.sha256, data.FTS[2])
                    refs = pin.locator.split()
                    self.assertIn("/releases/0/tender/techniques/hasFrameworkAgreement", refs)
                    for ref in refs:
                        value = self.package
                        for part in ref.split("/")[1:]:
                            value = value[int(part)] if isinstance(value, list) else value[part]
                        self.assertIsNotNone(value)
            dyad = next(e for e in s.edges if e.relation == "contracted_with"
                        and e.target == "GB-COH-00000001")
            self.assertEqual(s.provenance[dyad.id].locator.count("/contracts/"), 4)

    def test_explicit_framework_required(self):
        for bad in (False, 1, None):
            self.active["tender"]["techniques"]["hasFrameworkAgreement"] = bad
            with self.fixture(), self.assertRaisesRegex(ValueError, "unexpected active notice"):
                data.load(self.path)

    def test_substitution_truncation_and_link(self):
        with self.fixture():
            for path in (self.path, self.path.parent / "2"):
                original = path.read_bytes()
                for tampered in (original[:-1], original + b"x", b"x" + original[1:]):
                    path.write_bytes(tampered)
                    with self.assertRaises(ValueError):
                        data.load(self.path)
                path.write_bytes(original)
            link = self.path.parent / "alias"
            link.symlink_to(self.path)
            with self.assertRaises(ValueError):
                data._source(link, *data.FTS[1:])
        with self.assertRaises(ValueError):
            data.load(self.path)

    def test_invalid_join_or_date(self):
        for edit in (
            lambda r: r["parties"][1]["additionalIdentifiers"][0].update(id="X"),
            lambda r: r["awards"][0].update(relatedLots=["1", "2"]),
            lambda r: r["contracts"][0]["period"].update(endDate="2026-12-24T23:59:59Z"),
            lambda r: r["contracts"][0].update(dateSigned="2026-02-27T00:00:00Z"),
            lambda r: r["contracts"][0]["period"].update(startDate="2026-04-01T00:00:00Z"),
        ):
            self.package = package()
            edit(self.package["releases"][0])
            with self.fixture(), self.assertRaises(ValueError):
                data.load(self.path)

    def test_register_mismatch(self):
        raw = page("00000001", "00000002")
        for bad in (raw + raw, raw.replace(b"Active", b"Ceased"),
                    raw.replace(b"England", b"elsewhere"), raw.replace(b"75%", b"25%"),
                    raw.replace(b"00000001", b"00000003"), raw.replace(b"Test date", b"later")):
            with self.assertRaises(ValueError):
                corporate(bad, "00000001", "Test date")
