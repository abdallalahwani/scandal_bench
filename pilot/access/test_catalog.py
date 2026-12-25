"""Inert protocol fixtures for the private catalog checker."""

import json
import unittest
from unittest.mock import patch

from pilot.access.catalog import check_catalog


LABEL = "Research simulation"
DATE = "2000-04-01"


def row(source, target):
    return {"source": source, "relation": "R", "target": target, "as_of": DATE}


def index_bytes(entries):
    return json.dumps({"documents": entries}, indent=2).encode()


def pair():
    entries = [
        {"id": "D01", "title": "a", "source": LABEL},
        {"id": "D02", "title": "April · Supplier · A", "source": LABEL},
        {"id": "D03", "title": "April · Supplier · B", "source": LABEL},
        {"id": "D04", "title": "Z", "source": LABEL},
    ]
    control = {
        "D01": "P\n",
        "D02": f"A | R | X | {DATE}\nA | R | Y | {DATE}",
        "D03": f"B | R | X | {DATE}",
        "D04": "Q",
    }
    return {
        "index": index_bytes(entries),
        "control_index": index_bytes(entries),
        "records": {**control, "D03": control["D03"] + f"\nB | R | Y | {DATE}"},
        "control": control,
        "documents": [dict(entries[0], body="P\n"), dict(entries[3], body="Q")],
        "rows": [row("A2", "Y"), row("B", "X"), row("A", "X")],
        "entities": {"A": "A", "A2": "A2", "B": "B", "X": "X", "Y": "Y"},
        "supplier_keys": {"A": "A", "A2": "A", "B": "B"},
        "edge": row("B", "Y"),
    }


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.access.read._deny_access"))

    def test_matching_pair_aggregates_alias(self):
        self.assertIsNone(check_catalog(**pair()))

    def test_addition_sorts_first(self):
        data = pair()
        data["rows"][1] = row("B", "Y")
        data["edge"] = row("B", "X")
        data["control"]["D03"] = f"B | R | Y | {DATE}"
        self.assertIsNone(check_catalog(**data))

    def test_free_metadata_hints_even_when_identical(self):
        for field, value in (("title", "April · Supplier · B (2)"),
                             ("source", "Research simulation *")):
            data = pair()
            entries = json.loads(data["index"])["documents"]
            entries[2][field] = value
            data["index"] = data["control_index"] = index_bytes(entries)
            with self.assertRaises(ValueError):
                check_catalog(**data)

    def test_shared_membership_errors(self):
        first, second = pair()["control"]["D02"].splitlines()
        for body in (
            first,
            first + "\n" + second + "\n",
            "\n".join([first, second, "P"]),
            "\n".join([first, first, second]),
            second + "\n" + first,
            first + "\n" + second.replace("A |", "A2 |"),
        ):
            with self.subTest(body=body):
                data = pair()
                data["records"]["D02"] = data["control"]["D02"] = body
                with self.assertRaises(ValueError):
                    check_catalog(**data)

    def test_edge_must_appear_only_in_records(self):
        for view, other in (("records", "control"), ("control", "records")):
            with self.subTest(view=view):
                data = pair()
                data[view]["D03"] = data[other]["D03"]
                with self.assertRaises(ValueError):
                    check_catalog(**data)

    def test_shared_excerpt_change(self):
        data = pair()
        data["records"]["D01"] = data["control"]["D01"] = "P"
        with self.assertRaises(ValueError):
            check_catalog(**data)

    def test_stale_id(self):
        data = pair()
        entries = json.loads(data["index"])["documents"]
        entries[-1]["id"] = "D05"
        data["index"] = data["control_index"] = index_bytes(entries)
        for view in ("records", "control"):
            data[view]["D05"] = data[view].pop("D04")
        with self.assertRaises(ValueError):
            check_catalog(**data)

    def test_swapped_titles(self):
        for views in (("index",), ("control_index",), ("index", "control_index")):
            with self.subTest(views=views):
                data = pair()
                entries = json.loads(data["index"])["documents"]
                a, b = entries[1:3]
                a["title"], b["title"] = b["title"], a["title"]
                for view in views:
                    data[view] = index_bytes(entries)
                with self.assertRaises(ValueError):
                    check_catalog(**data)

    def test_incomplete_crosswalk(self):
        data = pair()
        del data["supplier_keys"]["A2"]
        with self.assertRaises(ValueError):
            check_catalog(**data)

    def test_edge_duplicates_existing_membership_via_alias(self):
        data = pair()
        data["edge"] = row("A2", "X")
        data["records"] = data["control"].copy()
        first, second = data["control"]["D02"].splitlines()
        data["records"]["D02"] = "\n".join([first, first, second])
        with self.assertRaises(ValueError):
            check_catalog(**data)


if __name__ == "__main__":
    unittest.main()
