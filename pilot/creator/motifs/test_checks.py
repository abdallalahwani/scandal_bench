"""Synthetic contract tests for local observation and identity checks."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

from ..schema import Edge, Node
from ._checks import distinct, visible


class VisibilityTests(unittest.TestCase):
    cutoff = "2024-02-29"
    edge = Edge("e", "a", "evaluates", "b", "2024-02-28", "2024-03-01",
                "2024-02-28", ("r1", "r2"))

    def test_inclusive_days(self):
        for day in ("2024-02-28", self.cutoff, "2024-03-01"):
            with self.subTest(day=day):
                self.assertTrue(visible(self.edge, day))
        one_day = replace(self.edge, start=self.cutoff, published=self.cutoff,
                          end=self.cutoff, reads=("r1",))
        self.assertTrue(visible(one_day, self.cutoff))

    def test_open_end_still_requires_start_and_publication(self):
        edge = replace(self.edge, end=None)
        self.assertTrue(visible(edge, "2024-03-02"))
        for field in ("start", "published"):
            with self.subTest(field=field):
                future = replace(edge, **{field: "2024-03-01"})
                self.assertFalse(visible(future, self.cutoff))

    def test_expired_and_inverted_intervals(self):
        for end in ("2024-02-28", "2024-02-27"):
            with self.subTest(end=end):
                self.assertFalse(visible(replace(self.edge, end=end), self.cutoff))

    def test_only_canonical_calendar_days(self):
        for value in ("", "2024-02-30", "20240229", "2024-W09-4",
                      "2024-02-29T00:00:00", " 2024-02-29", 20240229, None):
            with self.subTest(cutoff=value):
                self.assertFalse(visible(self.edge, value))
            for field in ("start", "published", "end"):
                if field == "end" and value is None:
                    continue
                with self.subTest(field=field, value=value):
                    self.assertFalse(visible(replace(self.edge, **{field: value}),
                                             self.cutoff))

    def test_requires_nonempty_tuple_of_nonblank_read_ids(self):
        for reads in (None, (), "r1", ["r1"], ("",), ("r1", " \t"),
                      ("r1", None), (1,)):
            with self.subTest(reads=reads):
                self.assertFalse(visible(replace(self.edge, reads=reads), self.cutoff))


class DistinctTests(unittest.TestCase):
    graph = SimpleNamespace(nodes={
        "a": Node("a", "consultant", "one"),
        "b": Node("b", "manager", "two"),
        "c": Node("c", "manager", "three"),
        "alias": Node("alias", "manager", "one"),
        "blank": Node("blank", "manager", " \t"),
        "empty": Node("empty", "manager", ""),
    })

    def test_distinct_canonical_participants(self):
        self.assertTrue(distinct(self.graph, "a", "b", "c"))

    def test_repeated_id_and_cross_role_alias(self):
        for key in ("a", "alias"):
            with self.subTest(key=key):
                self.assertFalse(distinct(self.graph, "a", "b", key))

    def test_missing_or_unresolved_participants(self):
        for key in ("missing", "blank", "empty"):
            with self.subTest(key=key):
                self.assertFalse(distinct(self.graph, "a", key, "b"))


if __name__ == "__main__":
    unittest.main()
