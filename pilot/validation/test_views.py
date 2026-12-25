"""Inert structural probes only."""
import unittest
from copy import deepcopy

from views import verify_edges, verify_views


def view(body):
    return ({"documents": [{"id": key, "title": "t", "source": "s"}
                           for key in ("D01", "D10", "D100")]},
            {"D01": body, "D10": "z", "D100": ""})


LABELS = {"a": "M", "d": "Q"}
ROW = "M | r | Q | 2000-01-01"


class Views(unittest.TestCase):
    def setUp(self):
        self.base = view("a\nz")
        self.changed = view(f"a\n{ROW}\nz")

    def reject(self, changed, row=ROW, key="D01"):
        with self.assertRaises(ValueError):
            verify_views(self.base, changed, key, row, edge("d"), LABELS)

    def test_exact(self):
        for base, changed in (("a\nz", f"a\n{ROW}\nz"), ("a\nb", f"a\nb\n{ROW}"),
                              ("y\nz", f"{ROW}\ny\nz")):
            verify_views(view(base), view(changed), "D01", ROW, edge("d"), LABELS)

    def test_listing(self):
        for body in ("a\nz", f"a\n{ROW}x\nz", f"a\n{ROW}\n{ROW}\nz",
                     f"a\na\n{ROW}\nz", f"z\n{ROW}\na", f"a\nz\n{ROW}", f"{ROW}\na\nz",
                     f"A\n{ROW}\nz", f"a\n{ROW}\nz\n", f"a\r\n{ROW}\nz", f"a\n{ROW}\u2028z"):
            with self.subTest(body=body):
                self.reject(view(body))
        self.reject(self.changed, key="D10")
        self.reject(self.changed, key="D02")
        for row in ("", " ", "x\n", "x\ry", "x\u2028y", None):
            self.reject(self.changed, row)

    def test_independent_rendering(self):
        for row in ("a | r | d | 2000-01-01", ROW.replace("Q", "q"),
                    ROW.replace(" | ", "|"), ROW.replace("r", "s"), ROW[:-1] + "2"):
            with self.subTest(row=row):
                self.reject(view(f"a\n{row}\nz"), row)

    def test_duplicate_control_and_no_normalization(self):
        for base, changed in (("a\na", f"a\na\n{ROW}"), ("a\nA", f"a\nA\n{ROW}"),
                              ("a\r\nb", f"a\r\nb\n{ROW}"),
                              ("a\né", f"a\n{ROW}\ne\u0301")):
            with self.subTest(base=base), self.assertRaises(ValueError):
                verify_views(view(base), view(changed), "D01", ROW, edge("d"), LABELS)

    def test_serialized_key_order(self):
        docs = self.changed[0]["documents"]
        docs[0] = dict(reversed(list(docs[0].items())))
        self.reject(self.changed)

    def test_metadata_and_coverage(self):
        for change in (lambda docs: docs.reverse(), lambda docs: docs.pop(),
                       lambda docs: docs[0].update(title="T"),
                       lambda docs: docs[0].update(source="S")):
            pair = deepcopy(self.changed)
            change(pair[0]["documents"])
            self.reject(pair)
        for records in ({"D10": "Z"}, {"D02": ""}, {"D10": 1}):
            pair = deepcopy(self.changed)
            pair[1].update(records)
            self.reject(pair)
        del self.changed[1]["D10"]
        self.reject(self.changed)

    def test_identically_invalid_views(self):
        for key in ("D00", "D1", "D010", "D10", "D١١", "D01 ", "d01"):
            base, changed = deepcopy((self.base, self.changed))
            for index, records in (base, changed):
                index["documents"][2]["id"] = key
                records[key] = records.pop("D100")
            with self.assertRaises(ValueError):
                verify_views(base, changed, "D01", ROW, edge("d"), LABELS)
        for index, _ in (self.base, self.changed):
            index["documents"][0]["extra"] = ""
        self.reject(self.changed)


DAY = "2000-01-01"
IDS = {"a", "b", "c", "d"}


def edge(target):
    return dict(source="a", relation="r", target=target, as_of=DAY)


class Edges(unittest.TestCase):
    def setUp(self):
        self.base = [edge("b"), edge("c")]
        self.extra = edge("d")
        self.changed = [edge("b"), edge("d"), edge("c")]

    def test_exact(self):
        verify_edges(self.base, self.changed, self.extra, IDS, DAY)

    def test_unique_joint_pair_despite_repeated_individual_degrees(self):
        # a->b (2,1), c->d (1,2), inserted a->d (2,2).
        peers = [edge("b"), dict(edge("d"), source="c")]
        for suffix in ([], [dict(edge("b"), source="c", relation="q")],
                       [dict(edge("b"), source="c", as_of="2000-01-02")]):
            base = peers + suffix
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "degree pair"):
                verify_edges(base, base + [self.extra], self.extra, IDS, DAY)

    def test_only_inserted_pair_needs_a_match(self):
        # c->d remains a singleton while a->c matches a->b.
        base = [edge("b"), dict(edge("d"), source="c")]
        verify_edges(base, base + [edge("c")], edge("c"), IDS, DAY)

    def test_other_changes(self):
        for changed in (self.base, self.changed[::-1], self.changed[:-1],
                        self.changed + [edge("d")], self.changed + [edge("b")],
                        self.changed + [dict(edge("b"), source="c")],
                        self.base + [dict(self.extra, relation="R")]):
            with self.assertRaises(ValueError):
                verify_edges(self.base, changed, self.extra, IDS, DAY)

    def test_invalid_approval(self):
        for fields in (dict(target="a"), dict(source="z"), dict(target="z"),
                       dict(relation=" "), dict(relation=1), dict(extra="x"),
                       dict(as_of="2000-01-02"), dict(as_of="2000-02-31")):
            extra = dict(self.extra, **fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                verify_edges(self.base, self.base + [extra], extra, IDS, DAY)

    def test_comparators(self):
        for fields in (dict(relation="R"), dict(as_of="2000-01-02"),
                       dict(target="b"), dict(target="z")):
            base = [edge("b"), dict(edge("c"), **fields)]
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                verify_edges(base, base + [self.extra], self.extra, IDS, DAY)
