"""Inert temporary trees and spies. Never create a worker or load candidate code."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from pilot import release


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def group(files, prefix):
    return digest(encode({k: digest(v) for k, v in files.items() if k.startswith(prefix+"/")}))


class Materials(unittest.TestCase):
    def setUp(self):
        # Provision only an isolated copy of the reviewed verifier in memory.
        spec = importlib.util.spec_from_file_location("_measured_test", release.__file__)
        self.g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.g)
        self.assertIsNone(self.g._CURRENT)
        self.assertIsNone(release._CURRENT)
        self.assertFalse(release._OPERATIONS)
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.addCleanup(self.unlock)
        self.root = self.base/"sealed"
        self.ledger = self.base/"ledger"
        self.ledger.mkdir(mode=0o700)
        self.spy = Mock(return_value=None)

    def unlock(self):
        for path in self.base.rglob("*"):
            if not path.is_symlink() and path.is_dir():
                path.chmod(0o700)

    def provision(self, phase="build", *, corrupt=None, previous_changes=None,
                  material_changes=None, approval_changes=None, omit=None,
                  completion_changes=None, captured_changes=None):
        g = self.g
        host = g._installed(Path(g.__file__))
        interpreter = g._installed(Path(sys.executable))
        files = {"inputs/item": b"synthetic", "code/module": b"inert bytes",
                 "recipe/plan": b"no commands", "configuration/test": b"offline",
                 "dependencies/item": b"inert"}
        groups = {"inputs", "code", "dependencies", "configuration", "recipe"}
        case = digest(b"dummy")
        mapping = {}
        for name in g._MAPPING:
            files["mapping/"+name] = name.encode()
            mapping[name] = digest(name.encode())
        inputs = group(files, "inputs")
        files["science.json"] = encode(dict(case=case, mapping=mapping, inputs=inputs,
                                             verdict="ACCEPT"))
        m = g._Manifest(case_id=case, **mapping, inputs=inputs, code=group(files, "code"),
                        scientific_approval=digest(files["science.json"]))
        manifest = digest(encode(vars(m)))
        previous = capture = None
        common = {key: group(files, key) for key in groups}
        if phase in ("preflight", "launch"):
            groups.update(("assembly", "runtime"))
            files.update({"assembly/sample": b"empty", "runtime/config": b"deny"})
        if phase != "select":
            groups.add("previous")
            parent = g._PREVIOUS[phase]
            files["previous/phase"] = parent.encode()
            files["previous/output"] = b"sealed synthetic output"
            if parent != "select":
                common["previous"] = digest(b"ancestor")
            if parent == "preflight":
                common.update(assembly=group(files, "assembly"), runtime=group(files, "runtime"))
            common.update(material_changes or {})
            decision = dict(phase=parent, manifest=manifest, operator=os.geteuid(),
                            expires=4102444799, host=host, interpreter=interpreter, materials=common)
            decision.update(previous_changes or {})
            if omit:
                del common[omit]
            decision.setdefault("review", digest(encode(dict(decision, verdict="ACCEPT"))))
            decision.setdefault("allow", True)
            files["previous/decision.json"] = encode(decision)
            previous = digest(files["previous/decision.json"])
            approval = dict(case=case, phase=parent, manifest=manifest,
                            decision=previous, output=digest(files["previous/output"]), verdict="ACCEPT")
            if phase in ("preflight", "launch"):
                approval["assembly"] = group(files, "assembly")
            if phase == "launch":
                approval["runtime"] = group(files, "runtime")
            invocation = digest(b"prior attempt")
            receipt = dict(approval, invocation=invocation, started=1, finished=2, exit_code=0)
            del receipt["verdict"]
            receipt.update(completion_changes or {})
            retained = {"decision.json": files["previous/decision.json"],
                        "output": files["previous/output"], "completion.json": encode(receipt)}
            retained.update(captured_changes or {})
            directory = Path(tempfile.mkdtemp(dir=self.base))
            for name, data in retained.items():
                (directory/name).write_bytes(data)
                (directory/name).chmod(0o400)
            directory.chmod(0o500)
            capture = g._Completion(directory, g._measure(directory)[0], invocation)
            approval["completion"] = digest(retained["completion.json"])
            approval.update(approval_changes or {})
            files["previous/approval"] = encode(approval)
        scope = dict(phase=phase, manifest=manifest, operator=os.geteuid(), expires=4102444800,
                     host=host, interpreter=interpreter,
                     materials={k: group(files, k) for k in groups})
        files["implementation.json"] = encode(dict(scope, verdict="ACCEPT"))
        files["decision.json"] = encode(dict(scope, allow=True,
                                             review=digest(files["implementation.json"])))
        grant = identity = None
        if phase == "launch":
            files["runtime.json"] = encode(dict(scope, verdict="ACCEPT", role="runtime"))
            runtime = digest(files["runtime.json"])
            files["ceo.json"] = encode(dict(scope, attempts=1, runtime=runtime,
                                            decision=digest(files["decision.json"])))
            grant = g._Launch(manifest, group(files, "assembly"), runtime, digest(files["ceo.json"]),
                              scope["expires"], self.ledger)
            identity = g._identity(self.ledger.stat())
        if corrupt:
            files[corrupt] = b"substituted"
        for name, data in files.items():
            path = self.root/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            path.chmod(0o400)
        for path in self.root.iterdir():
            if path.is_dir():
                path.chmod(0o500)
        self.root.chmod(0o500)
        self.files = files
        self.d = g._Deployment(phase, os.geteuid(), scope["expires"], self.root,
                               g._measure(self.root)[0], host, interpreter, identity, previous,
                               digest(b"ancestor") if phase not in ("select", "freeze") else None)
        g._CURRENT = g._Policy(m, manifest, frozenset() if grant else frozenset({phase}), grant, self.d, capture)
        g._OPERATIONS = {phase: self.spy}

    def deny(self, deployment=None):
        with self.assertRaises(PermissionError):
            self.g.require_current(self.d if deployment is None else deployment)
        self.spy.assert_not_called()

    def test_phase_scope(self):
        for phase in ("select", "freeze", "build", "package", "preflight"):
            with self.subTest(phase=phase):
                self.spy.reset_mock()
                self.root = self.base/phase
                self.provision(phase)
                self.deny(phase)
                self.g.require_current(self.d)
                self.spy.assert_called_once()
                self.assertEqual(list(self.ledger.iterdir()), [])

    def test_inactive_policy_or_missing_operation(self):
        self.provision("launch")
        with patch.object(self.g, "_CURRENT", None):
            self.deny()
            with self.assertRaises(PermissionError):
                self.g._reserve(None, self.d)
        with patch.object(self.g, "_OPERATIONS", {}):
            self.deny()
        self.assertFalse(list(self.ledger.iterdir()))

    def test_tampered_trust_bindings(self):
        self.provision("launch")
        g = self.g
        policy = g._CURRENT
        for key in ("manifest", "assembly", "runtime_approval", "ceo_release"):
            grant = replace(policy.launch, **{key: digest(b"replayed")})
            g._CURRENT = replace(policy, launch=grant)
            self.deny()
        for name in policy.manifest.__annotations__:
            for bad in (digest(b"substituted"), next(iter(g._RETIRED))):
                changed = replace(policy.manifest, **{name: bad})
                g._CURRENT = replace(policy, manifest=changed,
                                     approved_manifest=digest(encode(vars(changed))))
                self.deny()
        self.assertEqual(list(self.ledger.iterdir()), [])

    def test_measured_snapshot_only(self):
        self.provision()
        g = self.g
        old = g._CURRENT
        for kwargs in (dict(manifest=old.approved_manifest, inputs=old.manifest.inputs,
                            code=old.manifest.code), dict(path=self.root), dict(handler=self.spy)):
            with self.assertRaises(PermissionError):
                g.require_current("build", **kwargs)
            with self.assertRaises(PermissionError):
                g.require_current(self.d, **kwargs)
        self.deny("build")
        self.deny(replace(self.d))
        with patch.object(g, "_OPERATIONS", {}):
            self.deny()
        self.assertIsNone(g.require_current(self.d))
        snapshot, = self.spy.call_args.args
        self.assertEqual(snapshot, self.files)
        with self.assertRaises(TypeError):
            snapshot["inputs/item"] = b"other"

    def test_stale_directory_same_path_identical_bytes(self):
        self.provision()
        old = self.base/"old"
        self.root.rename(old)
        shutil.copytree(old, self.root)
        self.deny()

    def test_symlinked_ancestor(self):
        self.provision()
        link = self.base/"alias"
        link.symlink_to(self.base, target_is_directory=True)
        self.g._CURRENT = replace(self.g._CURRENT, deployment=replace(self.d, root=link/"sealed"))
        self.deny(self.g._CURRENT.deployment)

    def test_symlinked_file(self):
        self.provision()
        parent = self.root/"inputs"
        parent.chmod(0o700)
        (parent/"item").rename(self.base/"outside")
        (parent/"item").symlink_to(self.base/"outside")
        parent.chmod(0o500)
        self.deny()

    def test_hardlink_even_outside_root(self):
        self.provision()
        os.link(self.root/"code/module", self.base/"copy")
        self.deny()

    def test_added_repackaged_material(self):
        self.provision()
        self.root.chmod(0o700)
        extra = self.root/"archive.zip"
        extra.write_bytes(b"inert")
        extra.chmod(0o400)
        self.root.chmod(0o500)
        self.deny()

    def test_file_replaced_same_content(self):
        self.provision()
        parent = self.root/"inputs"
        parent.chmod(0o700)
        shutil.copy2(parent/"item", parent/"new")
        (parent/"new").replace(parent/"item")
        parent.chmod(0o500)
        self.deny()

    def test_phase_operator_and_host(self):
        self.provision()
        g = self.g
        policy = g._CURRENT
        for delta in (dict(uid=-1), dict(host=digest(b"old checkout")), dict(phase="package"),
                      dict(expires=1), dict(interpreter=digest(b"old tool"))):
            d = replace(self.d, **delta)
            g._CURRENT = replace(policy, deployment=d, builds=frozenset({d.phase}))
            g._OPERATIONS = {d.phase:self.spy}
            self.deny(d)

    def test_old_host_path_even_with_identical_bytes(self):
        self.provision()
        copied = self.base/"old_checkout.py"
        shutil.copyfile(self.g.__file__, copied)
        with patch.object(self.g, "__file__", str(copied)):
            self.deny()

    def test_pinned_inventory_alone_is_insufficient(self):
        for name in ("science.json", "decision.json", "implementation.json", "previous/approval",
                     "previous/output", "mapping/scheme_passage", "recipe/plan", "inputs/item",
                     "dependencies/item", "configuration/test", "code/module", "assembly/sample",
                     "runtime/config", "runtime.json", "ceo.json"):
            with self.subTest(name=name):
                self.root = self.base/name.replace("/", "_")
                self.provision("launch", corrupt=name)
                self.deny()
                self.assertFalse(list(self.ledger.iterdir()))

    def test_mutation_while_reading(self):
        self.provision()
        g = self.g
        original = g._file
        def changed(parent, name, info):
            if name == "item" and info.st_ino == (self.root/"inputs/item").stat().st_ino:
                path = self.root/"inputs/item"
                path.chmod(0o600)
                path.write_bytes(b"edited")
                path.chmod(0o400)
            return original(parent, name, info)
        with patch.object(g, "_file", changed):
            self.deny()

    def test_identical_output_from_different_scope(self):
        for field, value in (("manifest", digest(b"older mapping")), ("phase", "select"),
                             ("allow", False), ("materials", {"inputs": digest(b"other inputs")})):
            with self.subTest(field=field):
                self.root = self.base/field
                # Pin the modified inventory afresh while retaining identical output bytes.
                self.provision(previous_changes={field: value})
                self.deny()
        self.root = self.base/"current"
        self.provision()
        stale = replace(self.d, previous_decision=digest(b"other decision"))
        self.g._CURRENT = replace(self.g._CURRENT, deployment=stale)
        self.deny(stale)

    def test_reapproved_preflight_drift_before_reservation(self):
        # All decision, review, inventory and grant hashes are recomputed.
        for source, fields in (
                ("material_changes", ("assembly", "runtime", "configuration", "dependencies",
                                      "recipe", "inputs", "code", "previous", "extra")),
                ("previous_changes", ("host", "interpreter", "operator", "review")),
                ("approval_changes", ("assembly", "runtime", "output", "decision"))):
            for field in fields:
                with self.subTest(source=source, field=field):
                    self.root = self.base/(source + field)
                    self.provision("launch", **{source: {field: digest(b"other")}})
                    self.deny()
                    self.assertFalse(list(self.ledger.iterdir()))

    def test_predecessor_requires_complete_materials_and_integer_expiry(self):
        for i, changes in enumerate([{"omit": "runtime"}, {"omit": "previous"},
                                     *({"previous_changes": {"expires": v}}
                                       for v in (False, True, 0, -1, 1.0, "1"))]):
            with self.subTest(changes=changes):
                self.root = self.base/str(i)
                self.provision("launch", **changes)
                self.deny()
                self.assertFalse(list(self.ledger.iterdir()))

    def test_independent_completion_required(self):
        self.provision("launch")
        g = self.g
        policy = g._CURRENT
        c = policy.completion
        copied = self.base/"copied"
        shutil.copytree(c.root, copied)
        for bad in (None, replace(c, root=self.root), replace(c, root=copied),
                    replace(c, invocation=digest(b"different attempt")),
                    replace(c, inventory=digest(b"unrelated recording"))):
            g._CURRENT = replace(policy, completion=bad)
            self.deny()
        self.assertFalse(list(self.ledger.iterdir()))

    def test_rehashed_completion_disagreement(self):
        for i, (key, value) in enumerate((
                ("exit_code", 1), ("exit_code", False), ("started", 3), ("finished", 4102444799),
                ("started", 0), ("finished", 4102444798), ("finished", True), ("invocation", digest(b"another")),
                ("output", digest(b"stale")), ("decision", digest(b"old")), ("phase", "build"),
                ("assembly", digest(b"other")), ("runtime", digest(b"other")),
                ("manifest", digest(b"old mapping")), ("extra", True))):
            with self.subTest(key=key):
                self.root = self.base/str(i)
                self.provision("launch", completion_changes={key: value})
                self.deny()
        self.assertFalse(list(self.ledger.iterdir()))

    def test_host_captured_bytes_and_approval(self):
        for i, key in enumerate(("decision.json", "output", "extra")):
            self.root = self.base/str(i)
            self.provision("launch", captured_changes={key: b"other"})
            self.deny()
        self.root = self.base/"wrong-approval"
        self.provision("launch", approval_changes={"completion": digest(b"older result")})
        self.deny()
        self.assertFalse(list(self.ledger.iterdir()))

    def test_selection_rejects_unsolicited_host_evidence(self):
        self.provision("freeze")
        g = self.g
        prior = g._CURRENT.completion
        self.root = self.base/"selection"
        self.provision("select")
        g._CURRENT = replace(g._CURRENT, completion=prior)
        self.deny()

    def test_linked_completion_denied(self):
        self.provision("launch")
        g = self.g
        c = g._CURRENT.completion
        link = self.base/"link"
        link.symlink_to(c.root)
        g._CURRENT = replace(g._CURRENT, completion=replace(c, root=link))
        self.deny()
        g._CURRENT = replace(g._CURRENT, completion=c)
        os.link(c.root/"output", self.base/"alias")
        self.deny()
        self.assertFalse(list(self.ledger.iterdir()))

    def test_mutated_completion_burns_reservation(self):
        self.provision("launch")
        g = self.g
        reserve = g._reserve
        def change(*args):
            result = reserve(*args)
            path = g._CURRENT.completion.root/"output"
            path.chmod(0o600)
            path.write_bytes(b"changed")
            path.chmod(0o400)
            return result
        with patch.object(g, "_reserve", change):
            self.deny()
        self.assertEqual(len(list(self.ledger.iterdir())), 1)

    def test_removed_host_completion_burns_reservation(self):
        self.provision("launch")
        g = self.g
        reserve = g._reserve
        def move(*args):
            result = reserve(*args)
            g._CURRENT.completion.root.rename(self.base/"moved")
            return result
        with patch.object(g, "_reserve", move):
            self.deny()
        self.assertEqual(len(list(self.ledger.iterdir())), 1)

    def test_preflight_requires_package_output_bound_to_assembly(self):
        self.provision("preflight", approval_changes={"assembly": digest(b"other")})
        self.deny()

    def test_changed_after_measurement(self):
        self.provision("launch")
        g = self.g
        reserve = g._reserve
        def swap(*args):
            result = reserve(*args)
            path = self.root/"inputs/item"
            path.chmod(0o600)
            path.write_bytes(b"mutated")
            path.chmod(0o400)
            return result
        with patch.object(g, "_reserve", swap):
            self.deny()
        self.assertEqual(len(list(self.ledger.iterdir())), 1)

    def test_revocation_after_reservation(self):
        self.provision("launch")
        g = self.g
        policy = g._CURRENT
        reserve = g._reserve
        def revoke(*args):
            result = reserve(*args)
            g._CURRENT = None
            return result
        with patch.object(g, "_reserve", revoke):
            self.deny()
        g._CURRENT = policy
        self.deny()
        self.assertEqual(len(list(self.ledger.iterdir())), 1)

    def test_expired_after_reservation(self):
        self.provision("launch")
        def now():
            return 4200000000 if list(self.ledger.iterdir()) else 4000000000
        with patch.object(self.g.time, "time", now):
            self.deny()
        self.deny()
        self.assertEqual(len(list(self.ledger.iterdir())), 1)

    def test_ledger_substitution(self):
        self.provision("launch")
        self.ledger.rename(self.base/"elsewhere")
        self.ledger.mkdir(mode=0o700)
        self.deny()

    def test_interrupted_reservation_and_claim_removal(self):
        self.provision("launch")
        with patch.object(os, "fsync", side_effect=OSError):
            self.deny()
        self.deny()
        claim, = self.ledger.iterdir()
        claim.unlink()
        self.deny()

    def test_concurrent_and_restarted_claim(self):
        self.provision("launch")
        def attempt(_):
            try:
                self.g.require_current(self.d)
                return True
            except PermissionError:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(4))), 1)
        self.g._CURRENT = replace(self.g._CURRENT)
        self.assertFalse(attempt(None))
        self.spy.assert_called_once()
        claim, = self.ledger.iterdir()
        self.assertEqual(claim.read_text(), self.g._CURRENT.launch.ceo_release)
