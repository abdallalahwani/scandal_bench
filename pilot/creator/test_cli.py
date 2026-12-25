"""Offline CLI checks. No external path is loaded."""
from contextlib import redirect_stdout
from dataclasses import replace
from hashlib import sha256
import io
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .__main__ import main
from .fixtures import blinded
from .schema import Edge, Node, Provenance, Role


def analogue():
    from . import data
    s = blinded(complete=True)
    at = data.CUTOFF
    edges = [replace(e, start=at, published=at, end=at, reads=("shared",))
             for e in s.edges]
    nodes = list(s.nodes) + [Node("B","buyer","B")]
    for n in s.nodes:
        if n.kind == "lot":
            edges.append(Edge("buyer"+n.id,"B","framework_buyer_for",n.id,at,at,at,("shared",)))
        else:
            edges.append(Edge("contract"+n.id,"B","contracted_with",n.id,at,at,at,("shared",)))
    pins = {e.id: Provenance(data.FTS[2],"/fixture/"+e.id) for e in edges}
    for i,page in enumerate(data.PAGES):
        key = f"parent{i}"
        nodes.append(Node(key,"parent",key))
        edges.append(Edge(key,key,"controls",f"s{i}",at,at,at,(key,)))
        pins[key] = Provenance(page[2],"/fixture/"+key)
    kinds = {n.id:n.kind for n in nodes}
    roles = tuple(dict.fromkeys(Role(kinds[e.source],e.relation,kinds[e.target]) for e in edges))
    hypotheses = (Role("parent","decision_role_at","buyer"), Role("actor","decision_role_at","buyer"),
                  Role("supplier","subcontract_to","supplier"))
    return replace(s,nodes=tuple(nodes),edges=tuple(edges),cutoff=at,provenance=pins,
                   roles=roles+hypotheses)


class PrivateCLI(unittest.TestCase):
    def test_inert_join_and_no_overwrite(self):
        with TemporaryDirectory() as d, patch("pilot.creator.data.load", return_value=analogue()) as load:
            out = Path(d)/"private.json"
            args = ["discover","--snapshot","unused","--output",str(out)]
            with patch.dict("os.environ", {"CREATOR_INSTRUCTION": "fixture"}), redirect_stdout(io.StringIO()) as log:
                main(args)
            self.assertIn(sha256(out.read_bytes()).hexdigest(),log.getvalue())
            self.assertEqual(stat.S_IMODE(out.stat().st_mode),0o600)
            result = json.loads(out.read_text())
            self.assertEqual(result["source_families"], {"Companies House":3,"Find a Tender":1})
            self.assertFalse(result["ranked"])
            self.assertEqual(result["operation"]["instruction"], "fixture")
            self.assertEqual(result["operation"]["argv"], args)
            self.assertEqual(result["publisher_family_count"], 2)
            self.assertEqual(len(result["provenance"]), len(analogue().edges))
            g = result["by_motif"]["framework_control"]
            self.assertEqual(g["witnesses"],6)
            self.assertEqual(g["shorter_contract"],6)
            self.assertEqual(g["shared_notice"],6)
            self.assertEqual(g["reads_2"],6)
            self.assertEqual(result["blinded_controls"][1]["status"],"no_eligible_target")
            first = result["blinded_controls"][0]
            self.assertEqual(first["audit"]["retained_rows"],3)
            self.assertFalse(first["performance_available"])
            self.assertEqual(first["support_status"], "infeasible_shared_source")
            self.assertEqual(first["audit"].get("examined",0),0)
            with self.assertRaises(FileExistsError):
                main(args)
            load.assert_called_once_with(Path("unused"))

    def test_reject_inconsistent_sources(self):
        s = analogue()
        with TemporaryDirectory() as d, patch("pilot.creator.data.load", return_value=replace(s,provenance={})):
            with self.assertRaises(ValueError):
                main(["discover","--snapshot","unused","--output",str(Path(d)/"rejected")])
            self.assertEqual(json.loads((Path(d)/"rejected").read_text())["status"], "failed")

    def test_concurrent_destination(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        gate = Barrier(2)

        def write(_):
            gate.wait(timeout=5)
            try:
                main(["discover", "--snapshot", "unused", "--output", str(out)])
            except FileExistsError:
                return "occupied"
            return "ok"

        with TemporaryDirectory() as d, patch("pilot.creator.data.load", return_value=analogue()) as load:
            out = Path(d) / "private.json"
            with redirect_stdout(io.StringIO()), ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(write, range(2))), ["occupied", "ok"])
            load.assert_called_once()
            self.assertEqual(json.loads(out.read_text())["status"], "completed")
