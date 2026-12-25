from copy import deepcopy
import unittest

from pilot.creator.validation.audit import reconcile
from pilot.creator.validation.test_indirect import FOCUS, joined
from pilot.creator.validation.test_isolation import inert


class Accounting(unittest.TestCase):
    def test_receipt_and_altered_totals(self):
        with inert():
            from pilot.creator.discovery import discover
            raw = joined()
            complete = discover(raw)
            self.assertEqual(reconcile(complete, expected_ranked=(FOCUS,)), (4, 4, 4))
            for section, key in (("counts", "triples"), ("work", "motif_paths"),
                                 ("work", "motif_joins"), ("work", "motif_proposals"),
                                 ("contrasts", "supported"), ("work", "vetoed_witnesses")):
                bad = deepcopy(complete)
                bad[section][key] += 1
                with self.subTest(field=key), self.assertRaises(ValueError):
                    reconcile(bad, expected_ranked=(FOCUS,))
            for section, key, value in (("replay", "snapshot_sha256", ""),
                                        ("replay", "minimum_peers", 2),
                                        ("replay", "limit", 1),
                                        ("replay", "limit", True),
                                        ("replay", "limit", 4.0),
                                        ("replay", "seed", False),
                                        ("comparisons", "peer_counts", {"03": 4}),
                                        ("comparisons", "minimum_met", 4.0),
                                        ("comparisons", "minimum_met", 0),
                                        ("comparisons", "peer_counts", {"3": 3}),
                                        ("counts", "degree_histogram", {"1": 23}),
                                        ("counts", "eligible", -1)):
                bad = deepcopy(complete)
                bad[section][key] = value
                with self.subTest(field=key), self.assertRaises(ValueError):
                    reconcile(bad, expected_ranked=(FOCUS,))
            bad = deepcopy(complete)
            bad["comparisons"]["score"]["unique"] = 5
            with self.assertRaisesRegex(ValueError, "unique values"):
                reconcile(bad, expected_ranked=(FOCUS,))
            bad = deepcopy(complete)
            bad["ranked"][0]["candidate"]["source"] = "substitution"
            with self.assertRaisesRegex(ValueError, "ranked identities"):
                reconcile(bad, expected_ranked=(FOCUS,))
            bad = deepcopy(complete)
            bad["ranked"].append(bad["ranked"][0])
            bad["counts"].update(eligible=2, returned=2)
            with self.assertRaisesRegex(ValueError, "ranked identities"):
                reconcile(bad, expected_ranked=(FOCUS, FOCUS))
            capped = discover(raw, limit=1)
            self.assertTrue(capped["truncated"])
            self.assertEqual(reconcile(capped), (4, 4, 4))
            with self.assertRaises(ValueError):
                reconcile(dict(capped, truncated=False))

    def test_shared_target_layer_collapse(self):
        from dataclasses import replace
        from pilot.creator.validation.audit import comparison_available
        from pilot.creator.validation.test_indirect import link, snapshot
        with inert():
            from pilot.creator.discovery import withholding
            roles = [link("control", "p", "controls", "s")]
            notice = (link("f", "s", "framework_supplier_of", "l"),
                      link("buyer", "b", "framework_buyer_for", "l"))
            raw = snapshot(roles + [replace(e, reads=("notice",)) for e in notice])
            pins = dict(raw.provenance)
            pins["buyer"] = replace(pins["buyer"], sha256=pins["f"].sha256)
            out = withholding(replace(raw, provenance=pins), "framework_supplier_of")
            self.assertEqual(out["audit"]["retained_rows"], 1)
            self.assertEqual(out["audit"]["co_source_rows"], 1)
            self.assertFalse(comparison_available(out))
            if out["status"] == "complete":
                self.assertEqual(out["overall"]["total_candidates"], 0)
                self.assertEqual(out["audit"]["paired_targets"], 0)
            else:
                self.assertEqual(out["status"], "infeasible_shared_source")

    def test_role_exclusion_distinct_from_hub_cap(self):
        from dataclasses import replace
        from pilot.creator.schema import Role
        from pilot.creator.validation.test_indirect import link, snapshot
        with inert():
            from pilot.creator.discovery import discover
            raw = snapshot([link(str(i), "s"+str(i), "framework_supplier_of", "l")
                            for i in range(65)])
            excluded = discover(raw)
            self.assertFalse(excluded["truncated"])
            self.assertEqual(excluded["work"]["motif_skipped_undeclared_role"], 4160)
            self.assertEqual(reconcile(excluded), (4160, 0, 0))
            declared = Role("supplier", "subcontract_to", "supplier")
            capped = discover(replace(raw, roles=raw.roles + (declared,)))
            self.assertTrue(capped["truncated"])
            self.assertEqual(capped["work"]["motif_skipped_hub"], 4160)
            self.assertEqual(reconcile(capped), (4160, 0, 0))
            with self.assertRaises(ValueError):
                reconcile(dict(capped, truncated=False))
