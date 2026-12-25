import tempfile
import unittest

from pilot.creator.g2.evaluation.experiment import experiment
from pilot.creator.g2.evaluation.test_masking import fact, source, R
from pilot.creator.g2.schema import Candidate, partition_key


def generate(db, *, part, parts, stats):
    # Toy typed join only. The production generator has its own work budget.
    for a, b, x, y, mid in db.execute("""SELECT a.source,b.target,a.id,b.id,a.target
            FROM edges a JOIN edges b ON a.target=b.source
            WHERE a.relation='manages' AND b.relation='manages'"""):
        if partition_key(mid)%parts == part:
            stats.update(attempts=1, joins=1, emitted_paths=1)
            yield Candidate(a,R,b,(x,y),(),"two")


class Integration(unittest.TestCase):
    def test_mask_then_compare(self):
        rows = [fact("hidden","a","b",role=R),fact("left","a","x"),
                fact("right","x","b"),fact("other","d","p"),fact("last","p","f")]
        with tempfile.TemporaryDirectory() as root:
            result = experiment(source(rows),root,relation=R,generate=generate)
            self.assertEqual(result["generated"],2)
            self.assertTrue(result["performance_available"])
            self.assertEqual(result["details"][0]["paired"]["graph"]["worst"],2)
            single = experiment(source(rows[:3]),root,relation=R,generate=generate)
            self.assertFalse(single["performance_available"])
            self.assertEqual(single["recovered"],1)
            both = rows + [fact("collateral","d","f","hidden")]
            res = experiment(source(both),root,relation=R,generate=generate)
            self.assertFalse(res["performance_available"])
            self.assertEqual(result["pool_sha256"],res["pool_sha256"])

    def test_invalid_scoring_and_incomplete_partitions(self):
        from unittest.mock import patch
        from pilot.creator.g2 import controls
        score = controls.score
        def corrupt(db, **kw):
            work = score(db,**kw)
            db.execute("UPDATE scores SET n=100")
            return work
        def capped(db, **kw):
            kw["stats"]["truncated"] = 1
            yield from generate(db,**kw)
        rows = [fact("hidden","a","b",role=R),fact("left","a","x"),fact("right","x","b")]
        with tempfile.TemporaryDirectory() as root, patch.object(controls,"score",corrupt):
            with self.assertRaisesRegex(ValueError,"inconsistent masked matching"):
                experiment(source(rows),root,relation=R,generate=generate)
            res = experiment(source(rows),root,relation=R,generate=capped)
            self.assertEqual(res["status"],"truncated")
            self.assertFalse(res["performance_available"])

    def test_rebuild_order_interrupt_and_profiles(self):
        def interrupted(db, **kw):
            yield from generate(db, **kw)
            raise RuntimeError("interrupted")
        def stale(db, **kw):
            yield from generate(db, **kw)
            db.execute("UPDATE nodes SET degree=degree+7")
        rows = [fact("hidden","a","b",role=R),fact("left","a","x"),fact("right","x","b")]
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(RuntimeError,"interrupted"):
                experiment(source(rows),root,relation=R,generate=interrupted)
            with self.assertRaisesRegex(ValueError,"stale masked profile"):
                experiment(source(rows),root,relation=R,generate=stale)
            a = experiment(source(rows),root,relation=R,generate=generate,parts=1)
            b = experiment(source(rows[::-1]),root,relation=R,generate=generate,parts=16)
            for name in ("pool_sha256","funnel","details","missing_scores"):
                self.assertEqual(a[name],b[name])

    def test_validation_retained_inventory(self):
        from contextlib import closing
        from dataclasses import replace
        from hashlib import sha256
        import sqlite3
        from pilot.creator.g2.motifs import enumerate_candidates
        from pilot.creator.g2.schema import Role
        from pilot.creator.g2.store import build
        from pilot.creator.g2.validation.blind import closure

        def inventory(rows):
            return replace(source(rows),roles=(Role("org","controls","org"),
                                               Role("org","manages","org")))

        hidden = fact("hidden","a","b",role="controls")
        kept = [fact("z","d","e"),fact("c","d","f")]
        with tempfile.TemporaryDirectory() as root:
            for rows in ([hidden]+kept,[hidden],kept,[]):
                result = experiment(inventory(rows),root,relation="controls",
                                    generate=enumerate_candidates)
                with closing(sqlite3.connect(":memory:")) as db:
                    build(db,inventory(rows[::-1]))
                    counts = closure(db,result)
                    if not counts["retained_rows"]:
                        self.assertEqual(result["audit"]["retained_sha256"],sha256().hexdigest())
                    else:
                        db.execute("UPDATE edges SET locator='/changed' WHERE id='z'")
                        with self.assertRaisesRegex(ValueError,"masked inventory"):
                            closure(db,result)

    def test_digest_precedes_enumeration(self):
        def change_locator(db, **kw):
            db.execute("UPDATE edges SET locator='/changed'")
            yield from generate(db,**kw)
        rows = [fact("hidden","a","b",role=R),fact("left","a","x"),fact("right","x","b")]
        with tempfile.TemporaryDirectory() as root:
            a = experiment(source(rows),root,relation=R,generate=generate)
            b = experiment(source(rows[::-1]),root,relation=R,generate=change_locator)
            self.assertEqual(a["audit"]["retained_sha256"],b["audit"]["retained_sha256"])
