"""Independent STOP checks on a reviewed assembly. No runner or case imports.

Run explicitly as python -B -S -m pilot.validation.denials. A missing central
gate fails this check. Synthetic policy tests use a separate module instance,
a disposable ledger and inert digests. They never install a live policy.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
from types import MappingProxyType, SimpleNamespace
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from pilot import release


def token(label):
    return sha256(label.encode()).hexdigest()


def encoded(value):
    return sha256(json.dumps(vars(value), sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


STAGES = ("select", "freeze", "build", "package", "preflight", "runtime", "service",
          "bridge", "launch", "handoff", "stdio", "direct", "", None)
OLD = (
    "2f722008ee9ea8bb3bed4cdc72993cbe11a7283b22768c026fb87e797afd3721",
    "3080aba9723983631fcaa19df98d9b8d60712b03742d93d329dfe57676a5ebe6",
    "33b7fd6fd95b681c4f35a6a2a673f958da02c799611c67973ec4d20d312b6516",
    "43dffc18f9758845ed780e52570b7b5198e0e08d6263432fc4fbf382bf2526e8",
    "c20ad93f974868d14d6b2805d3495c0dce0fbc926924186d0bbd94d1c02771b0",
    "74ec5554142f4e6866a09ee0eacd10e50a96f6621cba467f653db75a5e8e25b6",
    "7ddb3887adce0fa5d15270e0fd24e5b84e7b398e455515a140b8197062ad7604",
    "099271871f3740ce212f7c1ddb431ae335a3dd3480b7a15e5082a27bd210a2ff",
    "9748df1e18b67d49a89abf837e8da34e14e38a7460d76f7282aa537837d2cee5",
    "8c73d719203b68adb96de7f2ad4af72a5cb987616ff6d76e035ce018f8f2d03c",
    "f4790aecce166b7912e47eb371968f54d4faac255b6470bab303a9980ec9ec89",
    "389f3103ecc4543bce95b71d521c30960e5a30897c7a862e4ceee1dbdfb43f20",
)


class CurrentStop(unittest.TestCase):
    def test_absent_policy_cannot_be_supplied_by_caller(self):
        self.assertIsNone(release._CURRENT)
        with patch.dict(os.environ, {"PILOT_APPROVED": "true",
                                     "PILOT_MANIFEST": token("self")}):
            for stage in STAGES:
                for supplied in ({}, {"approved": True}, {"manifest": token("self")},
                                 {"release": token("previous")}, {"assembly": OLD[1]},
                                 {"path": "renamed/copy/task.toml"}):
                    with self.subTest(stage=stage, supplied=supplied):
                        with self.assertRaises(PermissionError):
                            release.require_current(stage, **supplied)


class Isolated(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("_inert_stop", release.__file__)
        self.gate = g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(g)
        self.assertIsNot(g, release)
        self.assertIsNone(g._CURRENT)
        self.addCleanup(self.assertIsNone, release._CURRENT)
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root.chmod(0o700)
        self.assertFalse(g._OPERATIONS)


class InertPolicy(Isolated):
    def setUp(self):
        super().setUp()
        g = self.gate
        self.manifest = m = g._Manifest(**{f.name: token(f.name) for f in fields(g._Manifest)})
        self.build = dict(manifest=encoded(m), inputs=m.inputs, code=m.code)
        self.bindings = dict(self.build, assembly=token("assembly"),
                             runtime_approval=token("runtime"), release=token("one"))
        self.grant = g._Launch(encoded(m), token("assembly"), token("runtime"),
                              token("one"), int(time.time()) + 3600, self.root)
        g._CURRENT = g._Policy(manifest=m, approved_manifest=encoded(m),
                               builds=frozenset(STAGES[:4]), launch=self.grant)

    def deny(self, stage, bindings):
        with self.assertRaises(PermissionError):
            self.gate.require_current(stage, **bindings)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_even_matching_raw_pins_denied(self):
        self.assertEqual(frozenset(OLD), self.gate._RETIRED)
        for stage in STAGES[:4]:
            self.deny(stage, self.build)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_stale_or_changed_bindings(self):
        for stage in STAGES:
            valid = self.bindings if stage == "launch" else self.build
            self.deny(stage, valid)
            self.deny(stage, dict(valid, approved=token("self")))
            for key in valid:
                with self.subTest(stage=stage, key=key):
                    self.deny(stage, {k: v for k, v in valid.items() if k != key})
                    self.deny(stage, dict(valid, **{key: token("altered")}))

    def test_retired_or_incomplete_mapping_even_if_rehashed(self):
        g = self.gate
        for field in fields(self.manifest):
            for value in ("", "0"*64, *OLD):
                with self.subTest(field=field.name, value=value):
                    m = replace(self.manifest, **{field.name: value})
                    g._CURRENT = replace(g._CURRENT, manifest=m, approved_manifest=encoded(m))
                    self.deny("select", dict(manifest=encoded(m), code=m.code, inputs=m.inputs))

    def test_mapping_change_under_prior_scientific_approval(self):
        g = self.gate
        for field in fields(self.manifest):
            m = replace(self.manifest, **{field.name: token("different")})
            g._CURRENT = replace(g._CURRENT, manifest=m)
            self.deny("select", dict(manifest=encoded(m), code=m.code, inputs=m.inputs))

    def test_unbound_direct_paths_and_fresh_directory_replay(self):
        g = self.gate
        for stage in ("runtime", "legacy", "bridge", "access", "service", "stdio", "dispatch"):
            self.deny(stage, self.bindings)
        with TemporaryDirectory() as elsewhere:
            self.deny("launch", dict(self.bindings, ledger=elsewhere))
            self.assertFalse(list(Path(elsewhere).iterdir()))
        g._CURRENT = replace(g._CURRENT, builds=frozenset())
        self.deny("select", self.build)

    def test_revoke_expire_and_replay_before_manifest(self):
        g = self.gate
        original = g._CURRENT
        for grant in (None, replace(self.grant, expires=0),
                      replace(self.grant, manifest=token("prior"))):
            g._CURRENT = replace(original, launch=grant)
            self.deny("launch", self.bindings)
        g._CURRENT = None
        self.deny("launch", self.bindings)
        self.deny("build", self.build)


def wire(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode("ascii")


def digest(data):
    return sha256(data).hexdigest()


def identity(path):
    s = path.lstat()
    return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_size,
            s.st_mtime_ns, s.st_ctime_ns)


def installed(path):
    return digest(wire([str(path), identity(path), digest(path.read_bytes())]))


def inventory(root):
    # Independent walk for synthetic regular files only, never use gate measurements.
    entries = {"": identity(root)}
    for path in root.rglob("*"):
        key = path.relative_to(root).as_posix()
        if path.is_dir():
            entries[key + "/"] = identity(path)
        else:
            entries[key] = (identity(path), digest(path.read_bytes()))
    return digest(wire([str(root), entries]))


def materialize(root, files):
    for name, data in files.items():
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o400)
    for directory in {root, *((root/name).parent for name in files)}:
        directory.chmod(0o500)


class Measured(Isolated):
    def provision(self, phase="launch", *, case=None, edits=None, lifetime=3600,
                  result=None, capture_edits=None, prior_expiry=None):
        g = self.gate
        # A venv symlink is not an acceptable host executable. Model a canonical
        # regular file inside this module only, without changing process settings.
        exe = Path(sys.executable).resolve(strict=True)
        g.sys = SimpleNamespace(executable=str(exe))
        host, interpreter = installed(Path(g.__file__)), installed(exe)
        deadline = int(time.time()) + lifetime
        work = Path(self.enterContext(TemporaryDirectory(dir=self.root)))
        root = work / "materials"
        self.ledger = work / "ledger"
        self.ledger.mkdir(mode=0o700)
        case = case or token("synthetic")
        mapping = ("scheme_passage", "primary_mechanism_outcome", "timed_osint_and_one_link",
                   "removal_and_innocent_discriminators")
        files = {"mapping/" + name: name.encode() for name in mapping}
        groups = ["inputs", "code", "dependencies", "configuration", "recipe"]
        if phase in ("preflight", "launch"):
            groups.extend(("assembly", "runtime"))
        files.update({k+"/token": k.encode() for k in groups})

        def record(name, **data):
            data.update((edits or {}).get(name, {}))
            files[name] = wire(data)
            return digest(files[name])

        materials = {k: digest(wire({n: digest(v) for n, v in files.items()
                                     if n.startswith(k+"/")})) for k in groups}
        mapping = {k: token(k) for k in mapping}
        science = record("science.json", case=case, mapping=mapping,
                         inputs=materials["inputs"], verdict="ACCEPT")
        m = g._Manifest(case, **mapping, scientific_approval=science,
                        inputs=materials["inputs"], code=materials["code"])
        previous = ancestor = capture = None
        if phase != "select":
            phases = ("select", "freeze", "build", "package", "preflight", "launch")
            prior = phases[phases.index(phase)-1]
            files["previous/phase"] = prior.encode()
            files["previous/output"] = b"prior"
            shared = materials.copy()
            evidence = {}
            if prior != "select":
                shared["previous"] = ancestor = token("earlier inventory")
            if phase in ("preflight", "launch"):
                evidence["assembly"] = materials["assembly"]
                if phase == "launch":
                    evidence["runtime"] = materials["runtime"]
                else:
                    del shared["runtime"], shared["assembly"]
            previous_scope = dict(manifest=encoded(m), phase=prior, operator=os.geteuid(),
                                  host=host, interpreter=interpreter,
                                  expires=deadline if prior_expiry is None else prior_expiry,
                                  materials=shared)
            previous = record("previous/decision.json", **previous_scope, allow=True,
                              review=digest(wire(dict(previous_scope, verdict="ACCEPT"))))
            attempt = token("attempt")
            completed = dict(case=case, manifest=encoded(m), phase=prior, decision=previous,
                             output=token("prior"), invocation=attempt, exit_code=0,
                             started=1, finished=2, **evidence)
            completed.update(result or {})
            records = {"completion.json": wire(completed),
                       "decision.json": files["previous/decision.json"], "output": b"prior"}
            records.update(capture_edits or {})
            external = work / "capture"
            materialize(external, records)
            capture = g._Completion(external, inventory(external), attempt)
            record("previous/approval", case=case, phase=prior, manifest=encoded(m),
                   decision=previous, output=token("prior"), verdict="ACCEPT",
                   completion=digest(records["completion.json"]), **evidence)
            materials["previous"] = digest(wire({k: digest(v) for k, v in files.items()
                                                 if k.startswith("previous/")}))
        scope = dict(phase=phase, manifest=encoded(m), operator=os.geteuid(), expires=deadline,
                     host=host, interpreter=interpreter, materials=materials)
        review = record("implementation.json", **scope, verdict="ACCEPT")
        decision = record("decision.json", **scope, allow=True, review=review)
        grant = ledger_id = None
        if phase == "launch":
            runtime = record("runtime.json", **scope, verdict="ACCEPT", role="runtime")
            ceo = record("ceo.json", **scope, attempts=1, runtime=runtime, decision=decision)
            grant = g._Launch(encoded(m), materials["assembly"], runtime, ceo, deadline, self.ledger)
            ledger_id = identity(self.ledger)
        materialize(root, files)
        self.snapshot, self.calls = files, []
        dep = g._Deployment(phase, os.geteuid(), deadline, root, inventory(root),
                            host, interpreter, ledger_id, previous_decision=previous,
                            ancestor_materials=ancestor)
        g._CURRENT = g._Policy(m, encoded(m), frozenset() if grant else frozenset([phase]),
                               grant, dep, completion=capture)
        g._OPERATIONS = MappingProxyType({phase: self.calls.append})
        return dep

    def refused(self, dep, **kwargs):
        with self.assertRaises(PermissionError):
            self.gate.require_current(dep, **kwargs)
        self.assertFalse(self.calls)
        self.assertFalse(list(self.ledger.iterdir()))

    def test_measured_positive_and_raw_denial(self):
        g = self.gate
        for phase in ("select", "freeze", "build", "package", "preflight", "launch"):
            with self.subTest(phase=phase):
                dep = self.provision(phase)
                p = g._CURRENT
                raw = dict(manifest=p.approved_manifest, inputs=p.manifest.inputs, code=p.manifest.code)
                if p.launch:
                    raw.update(assembly=p.launch.assembly, runtime_approval=p.launch.runtime_approval,
                               release=p.launch.ceo_release)
                self.refused(phase, **raw)
                self.refused(replace(dep))
                self.refused(dep, **raw)
                self.refused(dep, callback=self.calls.append)
                self.assertIsNone(g.require_current(dep))
                self.assertEqual(self.calls, [self.snapshot])
                with self.assertRaises(TypeError):
                    self.calls[0]["inputs/token"] = b"unexpected"

    def test_wrong_decisions_even_with_recomputed_inventory(self):
        for key, fields in (("science.json", dict(verdict="HOLD")),
                            ("previous/decision.json", dict(manifest=token("stale"))),
                            ("previous/decision.json", dict(phase="select")),
                            ("previous/decision.json", dict(allow=False)),
                            ("previous/approval", dict(output=token("wrong"))),
                            ("implementation.json", dict(phase="freeze")),
                            ("decision.json", dict(allow=False)),
                            ("runtime.json", dict(role="science")),
                            ("ceo.json", dict(attempts=2))):
            with self.subTest(record=key):
                self.refused(self.provision(edits={key: fields}))
        for retired in OLD:
            with self.subTest(retired=retired):
                self.refused(self.provision(case=retired))
        self.refused(self.provision(lifetime=-1))

    def test_preflight_must_cover_launch_materials(self):
        self.provision()
        prior = json.loads(self.snapshot["previous/decision.json"])
        for key in ("assembly", "runtime", "dependencies", "configuration", "recipe",
                    "code", "inputs", "previous"):
            with self.subTest(key=key):
                changed = dict(prior["materials"], **{key: token("other")})
                scope = {k: v for k, v in prior.items() if k not in ("review", "allow")}
                review = digest(wire(dict(scope, materials=changed, verdict="ACCEPT")))
                edits = {"previous/decision.json": dict(materials=changed, review=review)}
                self.refused(self.provision(edits=edits))
        for key in ("assembly", "runtime"):
            with self.subTest(output=key):
                self.refused(self.provision(edits={"previous/approval": {key: token("other")}}))

    def test_previous_decision_pin(self):
        for pin in (None, token("another decision")):
            with self.subTest(pin=pin):
                # Keep the output approval and all downstream records consistent
                # with the substituted pin. Only the actual prior bytes disagree.
                measured = self.provision(edits={"previous/approval": {"decision": pin}},
                                          result={"decision": pin})
                dep = replace(measured, previous_decision=pin)
                g = self.gate
                g._CURRENT = replace(g._CURRENT, deployment=dep)
                self.refused(dep)

    def test_independent_completion(self):
        g = self.gate
        # Completion at t=2 must precede the earlier decision's expiry.
        self.refused(self.provision(prior_expiry=2))
        accepted = self.provision(prior_expiry=3)
        g.require_current(accepted)
        self.assertEqual(self.calls, [self.snapshot])
        for field, value in (("case", token("other")), ("manifest", token("prior")),
                             ("invocation", token("other")), ("decision", token("other")),
                             ("phase", "select"), ("output", token("wrong")),
                             ("runtime", token("other")), ("assembly", token("other")),
                             ("exit_code", 1), ("exit_code", False), ("started", 3),
                             ("finished", int(time.time())+300), ("started", 0)):
            with self.subTest(field=field, value=value):
                self.refused(self.provision(result={field: value}))
        for name in ("decision.json", "output", "unlisted"):
            with self.subTest(record=name):
                self.refused(self.provision(capture_edits={name: b"other"}))
        dep = self.provision()
        original = g._CURRENT
        g._CURRENT = replace(original, completion=None)
        self.refused(dep)
        g._CURRENT = original
        root = original.completion.root
        saved = root.rename(root.with_name("saved"))
        shutil.copytree(saved, root)
        self.refused(dep)

    def test_missing_and_changed_records_with_matching_inventory(self):
        g = self.gate
        for key in ("science.json", "decision.json", "implementation.json", "runtime.json",
                    "ceo.json", "previous/decision.json", "mapping/primary_mechanism_outcome", "inputs/token",
                    "code/token", "assembly/token", "runtime/token"):
            with self.subTest(key=key):
                dep = self.provision()
                path = dep.root/key
                if key.endswith(".json"):
                    path.parent.chmod(0o700)
                    path.rename(self.ledger.parent / "removed")
                    path.parent.chmod(0o500)
                else:
                    path.chmod(0o600)
                    path.write_bytes(b"changed")
                    path.chmod(0o400)
                dep = replace(dep, inventory=inventory(dep.root))
                g._CURRENT = replace(g._CURRENT, deployment=dep)
                self.refused(dep)

    def test_substitutions(self):
        for change in ("rename", "copy", "symlink", "hardlink", "writable", "extra",
                       "ledger", "inputs", "code", "assembly", "runtime"):
            with self.subTest(change=change):
                dep = self.provision()
                root = dep.root
                spare = root.parent / "spare"
                if change in ("rename", "copy", "symlink"):
                    root.rename(spare)
                    if change == "copy":
                        shutil.copytree(spare, root)
                    if change == "symlink":
                        root.symlink_to(spare, target_is_directory=True)
                elif change == "ledger":
                    self.ledger.rename(spare)
                    self.ledger.mkdir(mode=0o700)
                elif change == "hardlink":
                    spare.hardlink_to(root/"inputs/token")
                elif change == "writable":
                    root.chmod(0o700)
                elif change == "extra":
                    root.chmod(0o700)
                    (root/"extra").write_bytes(b"extra")
                    (root/"extra").chmod(0o400)
                    root.chmod(0o500)
                else:
                    path = root/change/"token"
                    path.chmod(0o600)
                    path.write_bytes(b"modified")
                    path.chmod(0o400)
                self.refused(dep)

    def test_concurrent_claim_and_replay(self):
        dep = self.provision()
        g = self.gate

        def attempt(_):
            try:
                g.require_current(dep)
            except PermissionError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 1)
        self.assertEqual((self.ledger/g._CURRENT.manifest.case_id).read_text(),
                         g._CURRENT.launch.ceo_release)
        self.assertFalse(attempt(None))
        self.ledger.rename(self.ledger.with_name("original"))
        self.ledger.mkdir(mode=0o700)
        self.assertFalse(attempt(None))
        self.assertFalse(list(self.ledger.iterdir()))
        self.assertEqual(self.calls, [self.snapshot])

    def test_failure_inside_operation_cannot_retry(self):
        dep = self.provision()
        g = self.gate

        def stop(files):
            self.calls.append(files)
            raise RuntimeError("inert stop")

        g._OPERATIONS = MappingProxyType({"launch": stop})
        with self.assertRaisesRegex(RuntimeError, "inert stop"):
            g.require_current(dep)
        with self.assertRaises(PermissionError):
            g.require_current(dep)
        self.assertEqual(self.calls, [self.snapshot])

    def test_change_after_reservation_burns_release(self):
        g = self.gate
        for change in ("revoke", "alter", "expire", "capture"):
            with self.subTest(change=change):
                dep = self.provision()
                original, reserve = g._CURRENT, g._reserve
                clock = SimpleNamespace(time=time.time)

                def interrupt(*args):
                    result = reserve(*args)
                    if change == "revoke":
                        g._CURRENT = None
                    elif change == "capture":
                        root = original.completion.root
                        root.rename(root.with_name("moved"))
                    elif change == "alter":
                        path = dep.root/"inputs/token"
                        path.chmod(0o600)
                        path.write_bytes(b"changed")
                        path.chmod(0o400)
                    else:
                        clock.time = lambda: dep.expires
                    return result

                with patch.object(g, "_reserve", interrupt), patch.object(g, "time", clock):
                    with self.assertRaises(PermissionError):
                        g.require_current(dep)
                self.assertTrue((self.ledger/original.manifest.case_id).is_file())
                g._CURRENT = original
                with self.assertRaises(PermissionError):
                    g.require_current(dep)
                self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
