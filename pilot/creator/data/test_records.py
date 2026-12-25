"""Synthetic structural tests for the release adapter."""

from copy import deepcopy
import unittest

from ._records import iter_contracts


def party(raw, role):
    return dict(id="GB-PPON-" + raw, name="Same label", roles=[role],
                identifier=dict(scheme="GB-PPON", id=raw))


def fixture():
    parties = [party("X", "supplier"), party("Y", "buyer"), party("Z", "supplier")]
    awards = [dict(id="A" + lot, status="active", suppliers=[dict(id=parties[i]["id"])],
                   relatedLots=[lot]) for i, lot in [(0, "2"), (2, "1")]]
    contracts = [dict(id="C" + lot, awardID="A" + lot, status="active",
                      dateSigned="2024-02-29T00:00:00Z",
                      period=dict(startDate="2024-02-29T00:00:01Z",
                                  endDate="2024-03-01T00:00:00Z")) for lot in ("1", "2")]
    return dict(buyer=dict(id=parties[1]["id"]), parties=parties, awards=awards,
                tender=dict(lots=[dict(id="1"), dict(id="2")]), contracts=contracts)


class Records(unittest.TestCase):
    def reject(self, path, *values):
        for value in values:
            with self.subTest(path=path, value=repr(value)[:40]):
                data = fixture()
                node = data
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                with self.assertRaises(ValueError):
                    next(iter_contracts(data))

    def test_explicit_indices_no_name_merge_or_mutation(self):
        data = fixture()
        self.assertEqual(list(iter_contracts(data)), [(0, 1, 1, 2, 0), (1, 0, 1, 0, 1)])
        self.assertEqual(data, fixture())

    def test_repeated_supplier_distinct_lots_and_equal_dates(self):
        data = fixture()
        data["parties"].pop()
        data["awards"][1]["suppliers"] = [dict(id="GB-PPON-X")]
        contract = data["contracts"][0]
        contract["period"] = dict.fromkeys(("startDate", "endDate"), contract["dateSigned"])
        self.assertEqual(list(iter_contracts(data)), [(0, 1, 1, 0, 0), (1, 0, 1, 0, 1)])
        data["awards"][1]["relatedLots"] = ["2"]
        with self.assertRaises(ValueError):
            next(iter_contracts(data))

    def test_identity(self):
        self.reject(("buyer", "id"), "missing", "GB-PPON-X", None)
        self.reject(("parties", 0, "roles"), ["buyer"], ["supplier", "buyer"], "supplier", [])
        self.reject(("parties", 1, "roles"), ["supplier"])
        self.reject(("parties", 0, "identifier", "scheme"), "other")
        self.reject(("parties", 0, "identifier", "id"), "Y", "", 0)
        self.reject(("parties", 0, "name"), None, " ")
        self.reject(("parties",), fixture()["parties"] + [party("W", "supplier")])

    def test_lists_and_ids(self):
        data = fixture()
        for path in [("parties",), ("awards",), ("contracts",), ("tender", "lots")]:
            items = data[path[0]] if len(path) == 1 else data["tender"]["lots"]
            self.reject(path, [], None, {}, [None], items + [deepcopy(items[0])])
            self.reject((*path, 0, "id"), 1, "", " ", None)
        lots = data["tender"]["lots"]
        lots.extend(dict(id=str(i)) for i in range(3, 257))
        self.assertEqual(len(list(iter_contracts(data))), 2)
        self.reject(("tender", "lots"), lots + [dict(id="257")])

    def test_references_and_coverage(self):
        self.reject(("awards", 0, "suppliers"), [], [{}], [dict(id="GB-PPON-Y")],
                    [dict(id="unknown")], [dict(id="GB-PPON-X"), dict(id="GB-PPON-Z")])
        self.reject(("awards", 0, "relatedLots"), [], ["1", "2"], ["3"], [2])
        self.reject(("contracts", 1, "awardID"), "A1", "unknown", [], None)
        self.reject(("contracts",), fixture()["contracts"][:1])
        for key in ("awards", "contracts"):
            self.reject((key, 1, "status"), "cancelled", None)

    def test_time(self):
        self.reject(("contracts", 1, "dateSigned"), "2024-02-29T00:00:02Z",
                    "2023-02-29T00:00:00Z", "2024-02-29", "2024-02-29T00:00:00+00:00",
                    "2024-02-29T00:00:00.0Z", None)
        self.reject(("contracts", 1, "period"), {}, None)
        self.reject(("contracts", 1, "period", "startDate"), "2024-03-01T00:00:01Z")
        self.reject(("contracts", 1, "period", "endDate"), "2024-02-29T00:00:00Z")
