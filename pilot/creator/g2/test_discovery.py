"""Small corporate software controls. No authentic input or historical execution."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from . import __main__, discovery, motifs
from .schema import Candidate, Edge, Node, Provenance, Role, Source, packed

DAY = "2025-06-01"
PRIOR = "2024-01-01"


def sample(n=4, *, reverse=False, cost=2, role="bid_for"):
    nodes, facts = {}, []
    roles = (Role("company","controls","company"), Role("company",role,"lot"))

    def add(k, u, r, v, doc, loc, when=DAY):
        for name in (u,v):
            nodes[name] = Node(name, "lot" if name.startswith("L") else "company", name)
        reads = (doc,) if r == "controls" else tuple(doc+str(j) for j in range(cost-1))
        facts.append((Edge(k,u,r,v,when,DAY,when,reads),
                      Provenance(sha256(doc.encode()).hexdigest(),packed(loc)),r))

    for j in range(n):
        i = str(j)
        add("p"+i,"P"+i,"controls","S"+i,"rights"+i,dict(votes_min=51,direct=True),PRIOR)
        for prefix in ("S","T"):
            add(prefix+i,prefix+i,role,"L"+i,"notice"+i,
                dict(bid_id=prefix+i,round=i,competitive=True,sole=True,
                     submitted=DAY,available_votes_min=60))
        if j:
            # Only the middle degree changes. The four endpoints remain matched.
            add("extra"+i,"S"+i,role,"Lextra"+i,"other"+i,{})
    seq = list(nodes.values())
    if reverse:
        facts.reverse()
        seq.reverse()
    return Source(DAY,roles,seq,facts,{"fixture": True})


class DiscoveryTests(TestCase):
    def run_sample(self, source, parts=1):
        with closing(sqlite3.connect(":memory:")) as db:
            return discovery.discover(source,db,parts=parts)

    def test_partition_and_permutation(self):
        runs = [self.run_sample(sample(reverse=k>1),k) for k in (1,2,8)]
        for result in runs:
            self.assertEqual(result["counts"]["proposals"],4)
            self.assertEqual(result["counts"]["witnesses"],4)
            self.assertEqual(result["comparisons"]["simple"]["max"],0)
            self.assertEqual(result["comparisons"]["n"]["min"],3)
            self.assertEqual(result["counts"]["eligible"],1, result["vetoes"])
            self.assertEqual(len(result["near_misses"]),3)
            self.assertEqual(len(result["event_review"]),4)
            self.assertFalse(result["event_review"][0]["metrics"]["reasons"])
            self.assertEqual(result["event_review"][0]["event"],["L0",None,"0"])
            self.assertEqual(result["ranked"][0]["candidate"]["source"],"P0")
            for key in ("witnesses","scores","decisions","proposals","edges","nodes","rejections"):
                self.assertEqual(result["replay"][key],runs[0]["replay"][key])

    def test_known_reverse_expired_vs_future(self):
        src = sample(1)
        edge,pin,fam = src.facts[0]
        old = replace(edge,id="old",source="T0",target="P0",end=PRIOR)
        result = self.run_sample(replace(src,facts=src.facts+[(old,pin,fam)]))
        self.assertEqual(result["rejected"],{"observed_dyad":1})
        late = replace(old,published="2026-01-01")
        result = self.run_sample(replace(src,facts=src.facts+[(late,pin,fam)]))
        self.assertEqual(result["counts"]["proposals"],1)
        self.assertEqual(result["counts"]["eligible"],0)

    def test_budget_and_diagnostic(self):
        self.assertEqual(self.run_sample(sample(cost=12))["counts"]["eligible"],1)
        over = self.run_sample(sample(cost=13))
        self.assertEqual(over["vetoes"]["read_budget"],4)
        self.assertFalse(over["ranked"])
        diag = self.run_sample(sample(role="supplier_of"))
        self.assertFalse(diag["ranked"])
        self.assertEqual(diag["vetoes"]["structural_only"],4)
        self.assertEqual(diag["coverage"]["controlled_procurement_companies"],4)

    def test_duplicates_and_incomplete(self):
        original = motifs.enumerate_candidates

        def twice(db, **kwargs):
            for item in original(db,**kwargs):
                yield item
                for key in ("attempts","joins","emitted_paths"):
                    kwargs["stats"][key] += 1
                yield item
        with mock.patch.object(motifs,"enumerate_candidates",twice):
            with self.assertRaisesRegex(ValueError,"Duplicate canonical witness"):
                self.run_sample(sample(),2)

        for field in ("complete","skipped","truncated"):
            def incomplete(db, **kwargs):
                yield from original(db,**kwargs)
                if field=="complete":
                    del kwargs["stats"]["complete"]
                else:
                    kwargs["stats"][field] = 1
            with mock.patch.object(motifs,"enumerate_candidates",incomplete):
                with self.assertRaisesRegex(ValueError,"completion"):
                    self.run_sample(sample(),2)
                from . import store
                with closing(sqlite3.connect(":memory:")) as db:
                    src = sample()
                    store.build(db,src)
                    with self.assertRaisesRegex(ValueError,"completion"):
                        discovery._enumerate(db,set(src.roles),2,motifs.enumerate_candidates)

    def test_removal_and_contrary_cost(self):
        from . import evaluation, store
        src = sample(cost=12)
        c = Candidate("P0","controls","T0",("p0","S0","T0"),(),"common_control")
        with closing(sqlite3.connect(":memory:")) as db:
            store.build(db,src)
            ev = evaluation.evaluate(db,c)
            a = ev["assessment"]
            a["counterevidence_ids"] = ["p1"]
            a["reachability"]["removed"] = a["reachability"]["after"]
            metrics = discovery._measure(db,c,dict(n=3,matched=1),ev)
            self.assertEqual(metrics["reads"],13)
            self.assertIn("read_budget",metrics["reasons"])
            self.assertIn("no_reversible_reach",metrics["reasons"])

    def test_cli_exclusive_and_failed(self):
        from . import data
        with TemporaryDirectory() as root, mock.patch.object(data,"load",create=True) as load:
            out = Path(root)/"out"
            args = ["discover","--source",str(Path(root)/"input"),"--output",str(out)]
            load.side_effect = lambda path: sample()
            __main__.main(args)
            receipt = json.loads((out/"receipt.json").read_text())
            self.assertEqual(receipt["status"],"completed")
            self.assertEqual((out/"receipt.json").stat().st_mode & 0o777,0o600)
            self.assertEqual(receipt["graph_sha256"],sha256((out/"graph.sqlite").read_bytes()).hexdigest())
            self.assertEqual(load.call_count,2)
            with self.assertRaises(FileExistsError):
                __main__.main(args)
            self.assertEqual(load.call_count,2)
            load.side_effect = RuntimeError("stop")
            with self.assertRaises(RuntimeError):
                __main__.main(args[:-1]+[str(Path(root)/"bad")])
            self.assertTrue((Path(root)/"bad/failure.json").exists())

    def test_contracts_distinct_from_active_awards(self):
        src = sample(1,role="supplier_of")
        unsigned = self.run_sample(src)
        self.assertEqual(unsigned["coverage"]["roles"],{"controls":1,"supplier_of":2})
        self.assertEqual(unsigned["coverage"]["motifs"],{"signed_control":1})
        contracts = [(Edge("c"+k,"B","contracted_with",k+"0",DAY,DAY,DAY,("contract",)),
                      Provenance("a"*64,"/contract/"+k),"synthetic") for k in "ST"]
        signed = self.run_sample(replace(src,nodes=src.nodes+[Node("B","buyer","B")],
                roles=src.roles+(Role("buyer","contracted_with","company"),),
                facts=src.facts+contracts),8)
        self.assertEqual(signed["coverage"]["motifs"],{"signed_control":1,"buyer_control":1})
        self.assertEqual(signed["counts"]["proposals"],1)
        self.assertEqual(signed["counts"]["alternate_witnesses"],1)
        self.assertEqual(signed["counts"]["eligible"],0)

    def test_interrupted_partition_and_bad_manifest(self):
        def interrupt(db, *, part, **kwargs):
            if part:
                raise InterruptedError
            return motifs.walk.enumerate_candidates(db,part=part,**kwargs)
        with mock.patch.object(motifs,"enumerate_candidates",interrupt):
            with self.assertRaises(InterruptedError):
                self.run_sample(sample(),2)
        with self.assertRaisesRegex(ValueError,"inventory"):
            self.run_sample(replace(sample(),metadata={"facts":{"controls":100}}))

    def test_repeated_lots_and_zero_population(self):
        src = sample(1)
        extra = [(replace(e,id=e.id+"b",target="Lb"),p,f) for e,p,f in src.facts[1:]]
        more = replace(src,nodes=src.nodes+[Node("Lb","lot","Lb")],facts=src.facts+extra)
        result = self.run_sample(more,8)
        self.assertEqual(result["counts"]["alternate_witnesses"],1)
        self.assertEqual(result["near_misses"][0]["metrics"]["documents"],2)
        empty = self.run_sample(sample(0))
        self.assertEqual(empty["counts"]["eligible"],0)
        self.assertIsNone(empty["comparisons"]["matched"]["mean"])

    def test_unresolved_observation_veto(self):
        src = sample()
        e,p,f = src.facts[0]
        invalid = (replace(e,id="broken",start="unknown"),p,f)
        result = self.run_sample(replace(src,facts=src.facts+[invalid]))
        self.assertEqual(result["vetoes"]["unresolved_observations"],4)
        self.assertFalse(result["ranked"])

    def test_silent_and_omitted_anchor(self):
        def omitted(db, **kwargs):
            stats = kwargs["stats"]
            stats.update(attempts=0,anchors=0,joins=0,skipped=0,truncated=0,
                         non_simple=0,emitted_paths=0,complete=1)
            return ()
        for generator in (lambda *a,**kw: (), omitted):
            with mock.patch.object(motifs,"enumerate_candidates",generator):
                with self.assertRaisesRegex(ValueError,"anchor coverage|completion"):
                    self.run_sample(sample(),8)

    def test_unrelated_path_and_premise_unit(self):
        from . import evaluation, store
        src = sample()
        c = Candidate("P0","controls","T0",("p0","S0","T0"),(),"common_control")
        with closing(sqlite3.connect(":memory:")) as db:
            store.build(db,src)
            ev = evaluation.evaluate(db,c)
            ctrl = dict(n=3,matched=1)
            trace = ev["assessment"]["reachability"]["after"]
            for path in (["@virtual","p0"],["p1","@virtual"]):
                trace["paths"] = [path]
                self.assertIn("unbound_virtual_path",discovery._measure(db,c,ctrl,ev)["reasons"])
            trace["paths"] = [["p0","@virtual"]]
            ev["assessment"]["supporting_ids"] = ["p1"]
            db.execute("UPDATE edges SET reads=(SELECT reads FROM edges WHERE id='S0') WHERE id='p0'")
            m = discovery._measure(db,c,ctrl,ev)
            self.assertIn("dependent_control_and_bids",m["reasons"])
            self.assertEqual(m["reads"],2)
            self.assertEqual(m["increment"],1)
            with self.assertRaisesRegex(ValueError,"margin"):
                discovery._score_row(dict(score=0,simple=0,hub=1,random=2,n=3,baseline=1,matched=1))

    def test_malformed_published_pair_blocks(self):
        src = sample()
        e,p,f = src.facts[0]
        for a,b in (("P0","T0"),("T0","P0")):
            for effect in ({"start":None},{"end":None},{"reads":()}):
                invalid = replace(e,id="reverse",source=a,target=b,**effect)
                for parts in (1,8):
                    r = self.run_sample(replace(src,facts=src.facts+[(invalid,p,f)]),parts)
                    self.assertEqual(r["rejected"],{"observed_dyad":1})
                    self.assertFalse(r["ranked"])

    def test_mask_input_substitution(self):
        from . import data
        src = sample()
        with TemporaryDirectory() as root, mock.patch.object(data,"load",create=True) as load:
            out = Path(root)/"out"
            load.side_effect = [src, replace(src,facts=src.facts[:-1])]
            with self.assertRaisesRegex(ValueError,"pre-mask"):
                __main__.main(["discover","--source",str(Path(root)/"input"),"--output",str(out)])
            self.assertFalse((out/"receipt.json").exists())

    def test_distinct_event_file_and_private_report(self):
        from . import data, explanation
        src = sample(1)
        e,p,f = src.facts[-1]
        # An additional bidder creates a second path at the same lot.
        third = replace(e,id="third",source="third")
        src = replace(src,nodes=src.nodes+[Node("third","company","third")],
                      facts=src.facts+[(third,replace(p,locator=p.locator.replace("T0","third")),f)])
        with TemporaryDirectory() as root, mock.patch.object(data,"load",return_value=src):
            out = Path(root)/"out"
            __main__.main(["discover","--source",str(Path(root)/"mid.json"),"--provisional","--output",str(out)])
            result = json.loads((out/"receipt.json").read_text())
            self.assertTrue(result["provisional"])
            events = json.loads((out/"events.json").read_text())
            self.assertEqual(len(result["near_misses"]),2)
            self.assertEqual(len(events),1)
            self.assertEqual(events[0]["witnesses"],2)
            self.assertEqual(result["shortlist_scope"]["rejected_events"],1)
            self.assertEqual((out/"shortlist.txt").read_text(),
                             explanation.shortlist(dict(result,near_misses=events)))

    def test_same_count_anchor_substitution(self):
        src = sample(9)
        for size in (1,8):
            def substitute(db, **kw):
                rows = list(motifs.walk.enumerate_candidates(db,**kw))
                if len(rows)>1:
                    rows[0] = rows[1]
                return iter(rows)
            with mock.patch.object(motifs,"enumerate_candidates",substitute):
                with self.assertRaisesRegex(ValueError,"Duplicate canonical witness"):
                    self.run_sample(src,size)

    def test_parallel_source_does_not_multiply_work(self):
        src = sample()
        e,p,f = src.facts[0]
        for size in (1,8):
            result = self.run_sample(replace(src,facts=src.facts+[(replace(e,id="z"),p,f)]),size)
            self.assertEqual(result["counts"]["witnesses"],4)

    def test_falsely_classified_non_simple(self):
        def missing(db, **kw):
            rows = list(motifs.walk.enumerate_candidates(db,**kw))
            if rows:
                kw["stats"]["emitted_paths"] -= 1
                kw["stats"]["non_simple"] += 1
                rows.pop()
            return iter(rows)
        with mock.patch.object(motifs,"enumerate_candidates",missing):
            with self.assertRaisesRegex(ValueError,"Incomplete anchor prefixes"):
                self.run_sample(sample(),8)

    def test_alternate_provisional_manifest_stops_before_graph(self):
        from . import data
        src = replace(sample(),metadata={"provisional":True})
        with TemporaryDirectory() as root, mock.patch.object(data,"load",return_value=src), \
                mock.patch.object(__main__,"discover") as discover:
            out = Path(root)/"out"
            with self.assertRaisesRegex(ValueError,"requires --provisional"):
                __main__.main(["discover","--source",str(Path(root)/"alternate.json"),
                               "--output",str(out)])
            discover.assert_not_called()
            self.assertEqual(list(out.iterdir()),[out/"failure.json"])
