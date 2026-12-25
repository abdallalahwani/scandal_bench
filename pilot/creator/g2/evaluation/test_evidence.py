from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch

from pilot.creator.g2.schema import Candidate, Edge, Node, Provenance, Role, Source, packed
from pilot.creator.g2.evaluation import evaluate
from pilot.creator.g2.store import build

DAY = "2010-10-10"
EARLY = "2010-09-10"
C = Candidate("parent","controls","right",("control","one","two"),(),"common_control")


def fact(i,a,role,b,date,unit,**fields):
    pin = Provenance(sha256(unit.encode()).hexdigest(),packed(fields))
    return Edge(i,a,role,b,date,DAY,date,(unit,)),pin,"fixture"


def inputs():
    common = dict(round="round",sole=True,competitive=True,submitted=DAY,available_votes_min=60)
    return [
        fact("control","parent","controls","left",EARLY,"registry",votes_min=60,direct=True),
        fact("one","left","bid_for","lot",DAY,"notice",bid_id="a",**common),
        fact("two","right","bid_for","lot",DAY,"notice",bid_id="b",**common)]


def check(rows):
    roles = (Role("company","controls","company"), Role("company","bid_for","lot"))
    nodes = {i for e,_,_ in rows for i in (e.source,e.target)}
    with closing(sqlite3.connect(":memory:")) as db:
        inventory = build(db,Source(DAY,roles,(Node(n,"lot" if n=="lot" else "company",n) for n in nodes),rows,{}))
        unresolved = sum(n for k,n in inventory["rejections"].items()
                         if k not in {"expired","future_start","future_publication"})
        db.execute("INSERT OR IGNORE INTO meta VALUES('unresolved',?)", (str(unresolved),))
        return evaluate(db,C)


class Evidence(unittest.TestCase):
    def test_bid_scope_and_restoration(self):
        result = check(inputs())
        self.assertEqual(result["reasons"],[])
        self.assertEqual(result["reads"],2)
        self.assertEqual(result["change"],1.)
        a = result["assessment"]
        for delta in (dict(before=a["after"]),dict(removed=a["after"]),dict(discriminators=[])):
            with patch("pilot.creator.g2.motifs.assess",return_value={**a,**delta}):
                self.assertEqual(check(inputs())["quality"],0.)

    def test_false_affirmative_and_rights(self):
        good = check(inputs())["assessment"]
        for i,change in [(0,dict(direct=False)),(0,dict(votes_min=50)),
                         (1,dict(bid_id="b")),(1,dict(sole=False)),
                         (2,dict(available_votes_min=40)),(2,dict(round="wrong"))]:
            import json
            rows = inputs()
            e,p,f = rows[i]
            rows[i] = e,replace(p,locator=packed({**json.loads(p.locator),**change})),f
            with patch("pilot.creator.g2.motifs.assess",return_value=good):
                self.assertEqual(check(rows)["quality"],0.)

    def test_joint_budget_and_duplicate_sources(self):
        for n in (11,12):
            rows = inputs()
            e,p,f = rows[0]
            rows[0] = replace(e,reads=tuple(str(i) for i in range(n))),p,f
            self.assertEqual(check(rows)["quality"],float(n==11))
        rows = inputs()
        e,p,f = rows[0]
        rows[0] = e,replace(p,sha256=rows[1][1].sha256),f
        self.assertIn("dependent_control_and_bids",check(rows)["reasons"])

    def test_observed_conflicting_majority(self):
        rows = inputs()+[fact("prior","other","controls","right",EARLY,
                              "registry2",votes_min=60,direct=True)]
        self.assertEqual(check(rows)["quality"],0.)

    def test_earlier_competition_and_later_control(self):
        import json
        rows = inputs()
        for i in (1,2):
            e,p,f = rows[i]
            day = f"2010-10-0{i}"
            rows[i] = (replace(e,start="2010-10-01"),replace(p,locator=packed(
                {**json.loads(p.locator),"submitted":day})),f)
        self.assertEqual(check(rows)["change"],1.)
        e,p,f = rows[0]
        rows[0] = replace(e,start="2010-10-02"),p,f
        self.assertEqual(check(rows)["change"],0.)
        rows[0] = replace(e,end="2010-09-30"),p,f
        with self.assertRaises(ValueError):
            check(rows)

    def test_stale_affirmative_cannot_override_interval_conflict(self):
        import json
        rows = inputs()
        for i in (1,2):
            e,p,f = rows[i]
            rows[i] = (replace(e,start="2010-10-01"),replace(p,locator=packed(
                {**json.loads(p.locator),"submitted":f"2010-10-0{i}"})),f)
        good = check(rows)
        self.assertEqual(good["quality"],1.)
        conflict = fact("intervening","other","controls","left",EARLY,"registry2",
                        votes_min=60,direct=True)
        expired = replace(conflict[0],end="2010-10-01"),*conflict[1:]
        duplicate = replace(rows[1][0],id="duplicate"),*rows[1][1:]
        other = replace(duplicate[0],source="other"),*duplicate[1:]
        blank = rows.copy()
        for i in (1,2):
            e,p,f = rows[i]
            blank[i] = e,replace(p,locator=packed({**json.loads(p.locator),"round":" "})),f
        late = [(replace(rows[0][0],published=DAY),*rows[0][1:])]+rows[1:]
        for bad in (blank, late, rows+[conflict],rows+[expired],rows+[duplicate],rows+[other]):
            self.assertEqual(check(bad)["quality"],0.)
            with patch("pilot.creator.g2.motifs.assess",return_value=good["assessment"]):
                self.assertEqual(check(bad)["quality"],0.)
