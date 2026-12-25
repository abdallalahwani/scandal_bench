"""Synthetic FTS projection checks, without network access."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import transactions as t


DAY = "2026-11-02"
URL = t.url_for(DAY)


def sample():
    parties = [{"id": "GB-PPON-A", "roles": ["buyer"]}]
    details = []
    for key in ("1", "2"):
        parties.append(dict(id=key, roles=["supplier", "tenderer"], name="REMOVED",
                            additionalIdentifiers=[dict(scheme="GB-COH", id=key.zfill(8))]))
        details.append(dict(id=key, status="valid", tenderers=[dict(id=key)], relatedLots=["L"]))
    return dict(ocid="ocds-h6vhtk-abcdef", id="123456-2026", date=DAY+"T11:00:00Z",
                buyer=dict(id="GB-PPON-A"), parties=parties, tender=dict(lots=[dict(id="L")]),
                bids=dict(details=details), awards=[dict(id="A", status="pending",
                suppliers=[dict(id="1")], relatedLots=["L"], date=DAY+"T10:00:00Z")])


def package(releases, links=None):
    return json.dumps(dict(releases=releases, links=links or {}, version="1.1")).encode()


class TestTransactions(unittest.TestCase):
    def test_explicit_bids(self):
        obj = t.page(package([sample()]), URL, DAY)
        self.assertNotIn("REMOVED", json.dumps(obj))
        first, second, award = obj["rows"]
        self.assertEqual((first["company"], second["company"]), ("GB-COH:00000001", "GB-COH:00000002"))
        self.assertEqual(first["event"], second["event"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["pointer"], "/releases/0/bids/details/0")
        self.assertIsNone(first["date"])
        self.assertEqual(award["status"], "pending")
        self.assertEqual(award["date"], DAY+"T10:00:00Z")

    def test_no_inference(self):
        obj = sample()
        obj.pop("bids")
        obj["awards"][0].pop("date")
        obj["awards"][0]["status"] = "active"
        obj["contracts"] = [dict(id="C", awardID="A", status="active", dateSigned=obj["date"])]
        row, = t.project(obj, 0, Counter())
        self.assertEqual(row["kind"], "award")
        self.assertIsNone(row["date"])
        self.assertEqual(row["contracts"][0]["signed"], obj["date"])

    def test_ambiguity(self):
        obj = sample()
        obj["bids"]["details"][1]["tenderers"].append(dict(id="1"))
        obj["parties"][1]["additionalIdentifiers"].append(dict(scheme="GB-COH", id="99999999"))
        self.assertFalse(list(t.project(obj, 0, Counter())))
        for suffix in t.BLOCK:
            self.assertFalse(list(t.project(dict(sample(), ocid="ocds-h6vhtk-"+suffix), 0, Counter())))
        for rid in ("017263-2026", "017889-2026"):
            self.assertFalse(list(t.project(dict(sample(), id=rid), 0, Counter())))

    def test_distinct_contract_links_and_lot_ambiguity(self):
        obj = sample()
        obj["bids"]["details"][0]["relatedLots"].append("L2")
        obj["awards"][0]["status"] = "active"
        obj["contracts"] = [dict(id=str(i), awardID=ref, status=status)
                            for i, (ref, status) in enumerate([
                                ("A", "active"), ("A", "active"), ("A", "cancelled"), ("B", "active")])]
        bid, award = t.project(obj, 0, Counter())
        self.assertEqual(bid["id"], "2")
        self.assertEqual([c["id"] for c in award["contracts"]], ["0", "1"])
        self.assertIsNone(award["contracts"][0]["signed"])

    def test_budget_before_request(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(t, "ROOT", Path(temp)), \
                patch.object(t, "CAP", t.PAGE - 1), patch.object(t, "fetch") as fetch:
            with self.assertRaises(ValueError):
                t.ingest(DAY)
            fetch.assert_not_called()

    def test_resume(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(t, "ROOT", Path(temp)), \
                patch.object(t, "FLOOR", 0), patch.object(t, "fetch") as fetch:
            fetch.side_effect = [package([sample()], {"next": URL+"&cursor=ABC"}), package([])]
            self.assertFalse(t.ingest(DAY)["complete"])
            self.assertTrue(t.ingest(DAY)["complete"])
            self.assertEqual(t.ingest(DAY)["counts"]["bid_valid"], 2)
            self.assertEqual(fetch.call_count, 2)
            with self.assertRaises(ValueError):
                t.page(package([], {"next": "https://invalid.example/"}), URL, DAY)
