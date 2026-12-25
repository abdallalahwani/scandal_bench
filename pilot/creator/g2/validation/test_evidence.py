from dataclasses import replace
from hashlib import sha256
import unittest

from ..schema import Edge, Node, Provenance
from .evidence import active, masked_ids, witness


D = "2026-01-02"
PRE = "2026-01-01"
POST = "2026-01-03"
NODES = tuple(Node(i, "corporate", i) for i in "abcdef")


def fact(i, a, b, *, reads=None, digest=None, relation="role", **dates):
    edge = Edge(i, a, relation, b, PRE, D, PRE, reads or (i,))
    return (replace(edge, **dates),
            Provenance(sha256((digest or i).encode()).hexdigest(), "/claims/" + i),
            "synthetic")


class Evidence(unittest.TestCase):
    def test_time(self):
        edge, pin, _ = fact("x", "a", "b", start=D, published=D)
        self.assertTrue(active(edge, pin, D))
        for field in (dict(published=POST), dict(start=POST, end=POST),
                      dict(start=PRE, end=PRE)):
            self.assertFalse(active(replace(edge, **field), pin, D))
        opened = replace(edge, end=None)
        self.assertTrue(active(opened, replace(pin, open_evidence="/open"), D))
        for e, p in ((opened, pin), (edge, replace(pin, locator=" ")),
                     (edge, replace(pin, sha256="f"*63)), (replace(edge, start=""), pin),
                     (replace(edge, reads=("x", "x")), pin)):
            with self.assertRaises(ValueError):
                active(e, p, D)

    def test_closure(self):
        nodes = NODES + (Node("alternate", "corporate", "a"),)
        rows = [fact("1", "a", "b"),
                fact("2", "b", "alternate", relation="other", end=PRE),
                fact("3", "c", "c", reads=("2", "x")),
                fact("4", "d", "e", digest="3"),
                fact("5", "e", "d", relation="other"),
                fact("6", "a", "b", published=POST, reads=("7",)),
                fact("7", "d", "f")]
        for stream in (rows, reversed(rows)):
            self.assertEqual(masked_ids(nodes, stream, D, ["1"]), set("12345"))
        with self.assertRaises(ValueError):
            masked_ids(nodes, rows, D, ["6"])
        with self.assertRaises(ValueError):
            masked_ids(nodes, rows + rows, D, ["1"])

    def test_orientation_and_cost(self):
        steps = [("1", "a", "role", "b", False), ("2", "c", "role", "b", True)]
        rows = [fact("1", "a", "b"), fact("2", "c", "b"),
                fact("3", "d", "f", reads=tuple(map(str, range(3, 13))))]
        units = list(map(str, range(1, 13)))

        def examine(records=rows, nodes=NODES, path=steps, expected=units):
            return witness(nodes, records, D, path, ("1", "2"), expected)

        self.assertEqual(examine(), (("a", "b", "c"), 12))
        for args in (dict(records=rows + [fact("13", "a", "d")], expected=units + ["13"]),
                     dict(nodes=(replace(NODES[0], canonical="c"),) + NODES[1:]),
                     dict(path=[steps[0], (*steps[1][:-1], False)]),
                     dict(expected=units[:-1]),
                     dict(records=[rows[0], fact("2", "c", "b", digest="1"), rows[2]]),
                     dict(records=[rows[0], fact("2", "c", "b", reads=("1", "2")), rows[2]]),
                     dict(records=[rows[0], fact("2", "b", "c"), rows[2]])):
            with self.subTest(fields=list(args)), self.assertRaises(ValueError):
                examine(**args)
