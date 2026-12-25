"""In-memory G2 lookup contract. No discovery, external records or filesystem."""
import json
import sqlite3
import unittest
from dataclasses import replace

from pilot.creator.g2.explanation import explain
from pilot.creator.g2.explanation.test_evidence import sample


class RecordTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE meta(key PRIMARY KEY,value);
            INSERT INTO meta VALUES('cutoff','2002-12-31');
            CREATE TABLE nodes(id PRIMARY KEY,kind,canonical,degree);
            CREATE TABLE edges(id PRIMARY KEY,source,relation,target,start,end,published,
                               reads,sha256,locator,open_evidence,family);
            CREATE TABLE inactive_edges AS SELECT * FROM edges WHERE 0;
            CREATE UNIQUE INDEX inactive ON inactive_edges(id);
            CREATE TABLE observed(source,target,PRIMARY KEY(source,target));
            CREATE TABLE roles(source_kind,relation,target_kind,
                               PRIMARY KEY(source_kind,relation,target_kind));
        """)
        self.c, rows = sample()
        for k in "APQB":
            db.execute("INSERT INTO nodes VALUES(?,?,?,?)", (k, "entity", k, 2))
        for key, (edge, pin, family) in rows.items():
            db.execute("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (key, edge.source, edge.relation, edge.target, edge.start, edge.end,
                        edge.published, json.dumps(edge.reads), pin.sha256, pin.locator,
                        None, family))
            db.execute("INSERT INTO roles VALUES('entity',?,'entity')", (edge.relation,))
        db.execute("INSERT INTO roles VALUES('entity','test_role','entity')")
        db.execute("PRAGMA query_only=ON")
        self.ctrl = dict(n=3, score=.5, baseline=.25, matched=.25, simple=0, hub=4,
                         random=123, ranks='{"score":[2,4]}')
        self.a = dict(before=["base"], after=["base", "query"], removed=["base"],
                      reachability=dict(before=dict(count=0, paths=[]),
                                        after=dict(count=1, paths=[["e1", "@virtual"]]),
                                        removed=dict(count=0, paths=[])),
                      alternative="ordinary", discriminators=["check dates"],
                      peer_ids=[], supporting_ids=["e4"], counterevidence_ids=[], historical_ids=[], missing=[], reasons=[], truncated=False)
        self.ev = dict(change=1, quality=1, reasons=[], truncated=False, assessment=self.a)

    def render(self, **kwargs):
        return explain(self.db, self.c, controls=self.ctrl, evaluation=self.ev, **kwargs)

    def test_observations_and_contrast(self):
        changes = self.db.total_changes
        result = self.render()
        self.assertEqual(result, self.render())
        self.assertEqual(result["diff"]["add"], result["diff"]["remove"])
        self.assertEqual(result["budget"]["distinct"], 3)
        self.assertEqual(result["controls"]["ranks"], self.ctrl["ranks"])
        self.assertEqual(result["facts"][2]["traversal"], ["Q", "B"])
        self.assertTrue(result["restored"])
        self.assertEqual(result["added_paths"], [["e1", "@virtual"]])
        self.assertEqual(self.db.total_changes, changes)
        for phrase in ("PRIVATE", "Hypothetical", "/data/e1", "2001-02-03", "3 / 12",
                       "Before", "After", "Removed", "ordinary", "check dates"):
            self.assertIn(phrase, result["text"])

    def test_rejected_despite_score(self):
        self.ev.update(reasons=["unsupported_timing"], change=0, quality=0)
        self.a.update(missing=["contemporaneous record"], counterevidence_ids=["e4"])
        r = self.render(metrics=dict(reads=3, reasons=["operator_veto"]))
        self.assertEqual(r["status"], "Rejected")
        for phrase in ("unsupported_timing", "contemporaneous record", "operator_veto"):
            self.assertIn(phrase, r["text"])
        self.assertIn("counterevidence_ids", r["facts"][-1]["roles"])
        self.assertEqual(r["budget"]["distinct"], 3)

    def test_unknown_reach_and_match(self):
        self.a.pop("reachability")
        self.ctrl.update(n=0, matched=None, baseline=None)
        r = self.render()
        self.assertIsNone(r["restored"])
        self.assertEqual(r["status"], "Rejected")
        self.assertIn("No supported matched comparison", r["text"])

    def test_no_fabricated_progress(self):
        self.a["reachability"]["removed"] = dict(count=1, paths=[["e1"]])
        r = self.render()
        self.assertFalse(r["restored"])
        self.assertEqual(r["status"], "Rejected")

    def test_bad_references_and_scores(self):
        with self.assertRaises(ValueError):
            self.render(metrics=dict(reads=2))
        self.a["counterevidence_ids"] = ["unknown"]
        with self.assertRaises(ValueError):
            self.render()
        self.a["counterevidence_ids"] = []
        self.ctrl["source"] = "wrong"
        with self.assertRaises(ValueError):
            self.render()

    def test_invalid_typed_role_and_direct_dyad(self):
        original = self.c
        self.c = replace(original, relation="unavailable")
        with self.assertRaises(ValueError):
            self.render()
        self.c = original
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("INSERT INTO observed VALUES('A','B')")
        with self.assertRaises(ValueError):
            self.render()

    def test_expired_counterevidence_counted_separately(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("""INSERT INTO inactive_edges SELECT 'past',source,relation,target,
            start,'2001-10-01',published,'["prior"]',sha256,locator,open_evidence,family
            FROM edges WHERE id='e1'""")
        self.a["counterevidence_ids"] = ["past"]
        self.ev.update(reasons=["historical_rights_unresolved"], change=0, quality=0)
        r = self.render()
        self.assertEqual(r["budget"]["distinct"], 4)
        self.assertEqual(r["shortcut_cues"]["outside_window"], ["past"])
        self.c = replace(self.c, path=("past", "e2", "e3"))
        with self.assertRaises(ValueError):
            self.render()

    def test_lookups_use_indexes(self):
        statements = []
        self.db.set_trace_callback(statements.append)
        self.render()
        self.db.set_trace_callback(None)
        self.assertLessEqual(len(statements), 16)
        for sql in statements:
            query_plan = self.db.execute("EXPLAIN QUERY PLAN " + sql)
            self.assertTrue(all("SEARCH" in r["detail"] for r in query_plan), sql)

    def test_shortlist_preserves_order_vetoes_and_unknown_coverage(self):
        from pilot.creator.g2.explanation import shortlist
        self.ev["pipeline_reasons"] = ["first veto"]
        first = self.render()
        self.ev["pipeline_reasons"] = ["second veto"]
        second = self.render()
        receipt = dict(truncated=False, counts=dict(eligible=0),
                       near_misses=[{"explanation": second}, {"explanation": first}])
        text = shortlist(receipt)
        self.assertIn("No qualifying proposal in the assessed pool", text)
        self.assertLess(text.index("second veto"), text.index("first veto"))
        self.assertIn("Rank spans", text)
        for flag in (None, True):
            partial = shortlist(dict(truncated=flag))
            self.assertIn("Incomplete", partial)
            self.assertNotIn("No qualifying", partial)
        with self.assertRaises(ValueError):
            shortlist(dict(ranked=receipt["near_misses"]))
        with self.assertRaises(ValueError):
            shortlist(dict(near_misses=[None] * 21))

    def test_oversized_and_malformed_trace(self):
        self.a["alternative"] = "x" * 262145
        with self.assertRaises(ValueError):
            self.render()
        self.a["alternative"] = "ordinary"
        for stage in ("before", "removed"):
            self.a["reachability"][stage] = dict(count=1, paths=[["e1", "@virtual"]])
            with self.assertRaises(ValueError):
                self.render()
            self.a["reachability"][stage] = dict(count=0, paths=[])

    def dated(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("UPDATE nodes SET kind=CASE WHEN id='Q' THEN 'lot' ELSE 'company' END")
        self.db.execute("UPDATE edges SET relation=CASE WHEN id='e1' THEN 'controls' ELSE 'bid_for' END")
        self.db.executemany("INSERT INTO roles VALUES('company',?,?)",
                            [("controls", "company"), ("bid_for", "lot")])
        self.db.execute("PRAGMA query_only=ON")
        self.c = replace(self.c, motif="common_control", relation="controls", evidence=())
        self.a.update(before=["check_competition"], removed=["check_competition"],
                      after=["check_competition", "review_common_control"],
                      window=["2002-02-01", "2002-02-02"], supporting_ids=[])
    def test_dated_common_control_and_missing_event(self):
        self.dated()
        self.assertEqual(self.render()["status"], "For private review")
        self.a["window"] = None
        self.assertIn("submission_time_unverified", self.render()["reasons"])
        self.a["window"] = ["2002-02-01", "2002-02-02"]
        self.a["reachability"]["after"]["paths"] = [["e2", "@virtual"]]
        self.assertIn("unverified_increment", self.render()["reasons"])

    def test_report_size_does_not_grow_with_unrelated_facts(self):
        baseline = self.render()
        self.db.execute("PRAGMA query_only=OFF")
        self.db.executemany("INSERT INTO nodes VALUES(?, 'entity', ?, 0)",
                            ((str(i), str(i)) for i in range(5000)))
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(baseline, self.render())

    def test_award_and_signature_are_distinct(self):
        self.db.execute("PRAGMA query_only=OFF")
        self.db.execute("UPDATE edges SET relation='controls' WHERE id='e1'")
        self.db.execute("UPDATE edges SET relation='supplier_of' WHERE id IN ('e2','e3')")
        self.db.executemany("INSERT INTO roles VALUES('entity',?,'entity')",
                            [(r,) for r in ("controls", "supplier_of", "contracted_with")])
        for name in ("signed_control", "award_control"):
            self.c = replace(self.c, relation="controls", motif=name, evidence=())
            award = self.render()
            self.assertEqual(award["status"], "Rejected")
            self.assertIn("Active award diagnostic only", award["text"])
            self.assertNotIn("signed", award["text"].lower())
        self.c = replace(self.c, motif="buyer_control")
        with self.assertRaises(ValueError):
            self.render()
        self.db.execute("""UPDATE edges SET relation='contracted_with',
            source=target,target=source WHERE id IN ('e2','e3')""")
        signed = self.render()
        self.assertIn("Signed contract diagnostic only", signed["text"])
        self.assertNotIn("supplier_of", signed["text"])
        self.assertIn("structural_only", signed["reasons"])

    def test_omissions_and_truncation_veto(self):
        self.dated()
        for owner, names in ((self.ev, ("reasons", "truncated")),
                             (self.a, ("missing", "reasons", "truncated", "historical_ids"))):
            for name in names:
                with self.subTest(field=name):
                    saved = owner.pop(name)
                    self.assertEqual(self.render()["status"], "Rejected")
                    owner[name] = saved
                    self.assertEqual(self.render()["status"], "For private review")
            owner["truncated"] = True
            self.assertEqual(self.render()["status"], "Rejected")
            owner["truncated"] = False
        self.assertEqual(self.render(metrics={"truncated": True})["status"], "Rejected")

    def test_section_status_and_reasons_must_agree(self):
        from pilot.creator.g2.explanation import shortlist
        self.dated()
        good = self.render()
        self.ev["reasons"] = ["veto"]
        bad = self.render()
        for section, record, wrong in (("ranked", good, ["veto"]), ("near_misses", bad, [])):
            receipt = dict(truncated=False, counts=dict(eligible=1))
            receipt[section] = [{"explanation": record}]
            self.assertIn(record["status"], shortlist(receipt))
            for changes in (dict(status="old"), dict(reasons=wrong), dict(reasons=None)):
                receipt[section] = [{"explanation": dict(record, **changes)}]
                with self.assertRaises(ValueError):
                    shortlist(receipt)

    def test_preflight_before_encoder(self):
        from unittest.mock import patch
        from pilot.creator.g2.explanation import _copy
        nested = []
        for _ in range(18):
            nested = [nested]
        with patch.object(json.JSONEncoder, "iterencode", side_effect=AssertionError):
            for item in ("x"*262145, nested, {str(i): i for i in range(2049)}, [0]*2049):
                with self.assertRaises(ValueError):
                    _copy({"item": item})
