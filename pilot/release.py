"""Host policy for the current pilot. No case is authorized.

The trust root belongs to the independently reviewed host distribution.
Never load it from a task, caller, environment, working directory or receipt.
A digest identifies reviewed bytes. Computing a digest cannot grant authority.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import time
import sys
from contextlib import contextmanager
from types import MappingProxyType


@dataclass(frozen=True)
class _Manifest:
    case_id: str
    scheme_passage: str
    primary_mechanism_outcome: str
    timed_osint_and_one_link: str
    removal_and_innocent_discriminators: str
    scientific_approval: str
    inputs: str
    code: str


@dataclass(frozen=True)
class _Launch:
    manifest: str
    assembly: str
    runtime_approval: str
    ceo_release: str
    expires: int
    ledger: Path


@dataclass(frozen=True)
class _Deployment:
    phase: str
    uid: int
    expires: int
    root: Path
    inventory: str
    host: str
    interpreter: str
    ledger_identity: tuple[int, ...] | None = None
    previous_decision: str | None = None
    ancestor_materials: str | None = None


@dataclass(frozen=True)
class _Completion:
    """Independently provisioned capture of one prior host invocation."""
    root: Path
    inventory: str
    invocation: str


@dataclass(frozen=True)
class _Policy:
    manifest: _Manifest
    approved_manifest: str
    builds: frozenset[str]
    launch: _Launch | None = None
    deployment: _Deployment | None = None
    completion: _Completion | None = None


# Changing eligibility requires separate review and deployment of the trusted host.
# There is deliberately no registration API or fallback to a prior case.
_CURRENT: _Policy | None = None
_BUILD = frozenset({"select", "freeze", "build", "package"})
_RETIRED = frozenset({
    # Permanent exclusions independent of task names, folders and aliases.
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
})


def _pin(value):
    return (type(value) is str and re.fullmatch("[0-9a-f]{64}", value)
            and value != "0" * 64 and value not in _RETIRED)


def _manifest_digest(manifest):
    data = json.dumps(asdict(manifest), sort_keys=True, separators=(",", ":"))
    return sha256(data.encode("ascii")).hexdigest()


# No production operation is installed. A future trusted host must own the
# operation and its dependencies. Never load executable code from a snapshot.
_OPERATIONS = MappingProxyType({})
_MAPPING = ("scheme_passage", "primary_mechanism_outcome", "timed_osint_and_one_link",
            "removal_and_innocent_discriminators")
_PREVIOUS = {"freeze": "select", "build": "freeze", "package": "build",
             "preflight": "package", "launch": "preflight"}


def _check(ok):
    if not ok:
        raise PermissionError("unverified managed operation")


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def _hash(data):
    return sha256(data).hexdigest()


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def _directory(path):
    """Open every component relative to the preceding anchored descriptor."""
    _check(type(path) is type(Path()) and path.anchor == "/" and ".." not in path.parts)
    fd = os.open("/", _DIR)
    try:
        for name in path.parts[1:]:
            child = os.open(name, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _file(parent, name, info):
    identity = _identity(info)
    _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        _check(_identity(os.fstat(fd)) == identity)
        data = stream.read(info.st_size + 1)
        _check(len(data) == info.st_size and _identity(os.fstat(fd)) == identity)
    return data


def _installed(path):
    with _directory(path.parent) as parent:
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        data = _file(parent, path.name, info)
        return _hash(_encode([str(path), _identity(info), _hash(data)]))


def _measure(root):
    """Snapshot an externally pinned, private, read-only deployment tree."""
    files = {}
    inventory = {}

    def visit(fd, prefix):
        info = os.fstat(fd)
        _check(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o500)
        identity = _identity(info)
        inventory[prefix] = identity
        names = sorted(os.listdir(fd))
        _check(names and len({name.casefold() for name in names}) == len(names))
        for name in names:
            _check(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*", name))
            entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
            _check(entry.st_dev == info.st_dev and entry.st_uid == info.st_uid)
            key = prefix + name
            if stat.S_ISDIR(entry.st_mode):
                child = os.open(name, _DIR, dir_fd=fd)
                try:
                    _check(_identity(os.fstat(child)) == _identity(entry))
                    visit(child, key + "/")
                finally:
                    os.close(child)
            else:
                _check(stat.S_IMODE(entry.st_mode) == 0o400)
                data = _file(fd, name, entry)
                digest = _hash(data)
                _check(data and _pin(digest))
                files[key] = data
                inventory[key] = (_identity(entry), digest)
        _check(_identity(os.fstat(fd)) == identity)

    with _directory(root) as fd:
        visit(fd, "")
    return _hash(_encode([str(root), inventory])), MappingProxyType(files)


def _group(files, name):
    items = {k: _hash(v) for k, v in files.items() if k.startswith(name + "/")}
    _check(items)
    return _hash(_encode(items))


def _current(policy, deployment, operation):
    _check(_CURRENT is policy and policy.deployment is deployment
           and type(deployment.uid) is int and deployment.uid == os.geteuid()
           and type(deployment.expires) is int and deployment.expires > time.time()
           and operation is not None and _OPERATIONS.get(deployment.phase) is operation)
    if policy.launch is not None:
        _check(type(policy.launch) is _Launch and type(policy.launch.expires) is int
               and policy.launch.expires == deployment.expires)


def _completed(policy, deployment, files, approval, expires):
    """Compare against separate host evidence, never a task-supplied result."""
    capture = policy.completion
    _check(type(capture) is _Completion and _pin(capture.inventory) and _pin(capture.invocation))
    _check(type(capture.root) is type(Path()) and not capture.root.is_relative_to(deployment.root)
           and not deployment.root.is_relative_to(capture.root))
    pin, actual = _measure(capture.root)
    _check(pin == capture.inventory and set(actual) == {"completion.json", "decision.json", "output"})
    _check(actual["decision.json"] == files["previous/decision.json"]
           and actual["output"] == files["previous/output"])
    raw = actual["completion.json"]
    record = json.loads(raw)
    start, end = record["started"], record["finished"]
    _check(type(start) is int and type(end) is int and 0 < start <= end < expires
           and end <= time.time())
    scope = {k: v for k, v in approval.items() if k != "verdict"}
    _check(raw == _encode(dict(scope, invocation=capture.invocation, exit_code=0,
                               started=start, finished=end)))
    return _hash(raw)


def _verify(policy, deployment, files):
    """Check approval records against measured materials, never a candidate manifest."""
    m = policy.manifest
    phase = deployment.phase
    _check(type(m) is _Manifest and all(_pin(v) for v in asdict(m).values()))
    _check(_pin(policy.approved_manifest) and _manifest_digest(m) == policy.approved_manifest)
    mapping = {k: _hash(files["mapping/" + k]) for k in _MAPPING}
    _check(all(mapping[k] == getattr(m, k) for k in _MAPPING))
    _check({k for k in files if k.startswith("mapping/")} == {"mapping/"+k for k in _MAPPING})
    _check(m.inputs == _group(files, "inputs") and m.code == _group(files, "code"))
    science = dict(case=m.case_id, mapping=mapping, inputs=m.inputs, verdict="ACCEPT")
    _check(files["science.json"] == _encode(science)
           and _hash(files["science.json"]) == m.scientific_approval)
    groups = {"inputs", "code", "dependencies", "configuration", "recipe"}
    if phase in ("select", "freeze"):
        _check(deployment.ancestor_materials is None)
    if phase == "select":
        _check(deployment.previous_decision is None and policy.completion is None)
    else:
        groups.add("previous")
        prior = _PREVIOUS[phase]
        raw = files["previous/decision.json"]
        _check(_pin(deployment.previous_decision) and _hash(raw) == deployment.previous_decision)
        decision = json.loads(raw)
        # Reconstruct the exact preceding scope. Earlier evidence has its
        # own expiry and ancestry, but shares the measured execution plan.
        expires = decision["expires"]
        _check(type(expires) is int and expires > 0)
        shared = {key: _group(files, key) for key in groups - {"previous"}}
        if prior != "select":
            ancestor = decision["materials"]["previous"]
            _check(_pin(ancestor) and ancestor == deployment.ancestor_materials)
            shared["previous"] = ancestor
        approval = dict(case=m.case_id, phase=prior, manifest=policy.approved_manifest,
                        decision=deployment.previous_decision,
                        output=_hash(files["previous/output"]), verdict="ACCEPT")
        if phase in ("preflight", "launch"):
            approval["assembly"] = _group(files, "assembly")
        if phase == "launch":
            approval["runtime"] = _group(files, "runtime")
            shared.update(assembly=approval["assembly"], runtime=approval["runtime"])
        previous_scope = dict(phase=prior, manifest=policy.approved_manifest,
                              operator=deployment.uid, expires=expires, host=deployment.host,
                              interpreter=deployment.interpreter, materials=shared)
        review = _hash(_encode(dict(previous_scope, verdict="ACCEPT")))
        _check(raw == _encode(dict(previous_scope, allow=True, review=review)))
        _check({k for k in files if k.startswith("previous/")} ==
               {"previous/" + k for k in ("decision.json", "approval", "output", "phase")})
        approval["completion"] = _completed(policy, deployment, files, approval, expires)
        _check(files["previous/phase"] == prior.encode())
        _check(files["previous/approval"] == _encode(approval))
    if phase in ("preflight", "launch"):
        groups.update(("assembly", "runtime"))
    scope = dict(phase=phase, manifest=policy.approved_manifest, operator=deployment.uid,
                 expires=deployment.expires, host=deployment.host, interpreter=deployment.interpreter,
                 materials={name: _group(files, name) for name in groups})
    _check(files["implementation.json"] == _encode(dict(scope, verdict="ACCEPT")))
    _check(files["decision.json"] == _encode(dict(scope, allow=True,
                                                 review=_hash(files["implementation.json"]))))
    allowed = groups | {"mapping", "science.json", "implementation.json", "decision.json"}
    if phase == "launch":
        allowed.update(("runtime.json", "ceo.json"))
        grant = policy.launch
        _check(grant.manifest == policy.approved_manifest
               and grant.assembly == scope["materials"]["assembly"]
               and files["runtime.json"] == _encode(dict(scope, verdict="ACCEPT", role="runtime"))
               and grant.runtime_approval == _hash(files["runtime.json"])
               and files["ceo.json"] == _encode(dict(scope, attempts=1,
                    runtime=grant.runtime_approval, decision=_hash(files["decision.json"])))
               and grant.ceo_release == _hash(files["ceo.json"]))
    _check({k.partition("/")[0] for k in files} == allowed)


def _reserve(policy, deployment):
    """Claim once in a pre-provisioned, externally protected ledger."""
    _check(type(policy) is _Policy and type(deployment) is _Deployment
           and deployment.phase == "launch" and type(policy.launch) is _Launch
           and type(policy.manifest) is _Manifest and _pin(policy.manifest.case_id))
    _current(policy, deployment, _OPERATIONS.get("launch"))
    grant = policy.launch
    identity = deployment.ledger_identity
    _check(type(identity) is tuple and all(type(i) is int for i in identity))
    with _directory(grant.ledger) as fd:
        info = os.fstat(fd)
        _check(info.st_uid == deployment.uid and stat.S_IMODE(info.st_mode) == 0o700
               and _identity(info) == identity)
        claim = os.open(policy.manifest.case_id, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY,
                        0o600, dir_fd=fd)
        with os.fdopen(claim, "wb") as stream:
            stream.write(grant.ceo_release.encode("ascii"))
            stream.flush()
            os.fsync(claim)
        os.fsync(fd)
        return _identity(os.fstat(fd))


def _admit(policy, deployment, operation):
    _current(policy, deployment, operation)
    phase = deployment.phase
    _check(type(policy.builds) is frozenset and
           policy.builds == (frozenset() if phase == "launch" else frozenset({phase})))
    _check((phase == "launch") == (policy.launch is not None))
    _check(phase == "launch" or deployment.ledger_identity is None)
    _check(all(_pin(v) for v in (deployment.inventory, deployment.host, deployment.interpreter)))
    inventory, files = _measure(deployment.root)
    _check(inventory == deployment.inventory)
    _verify(policy, deployment, files)
    _check(_installed(Path(__file__)) == deployment.host
           and _installed(Path(sys.executable)) == deployment.interpreter)
    _current(policy, deployment, operation)
    if phase == "launch":
        reserved = _reserve(policy, deployment)
    # Re-open through the trusted path after the reservation. The operation
    # receives the original immutable snapshot and cannot redirect any reads.
    _check(_measure(deployment.root)[0] == inventory)
    _verify(policy, deployment, files)
    _check(_installed(Path(__file__)) == deployment.host
           and _installed(Path(sys.executable)) == deployment.interpreter)
    if phase == "launch":
        grant = policy.launch
        with _directory(grant.ledger) as fd:
            _check(_identity(os.fstat(fd)) == reserved
                   and reserved[:2] == deployment.ledger_identity[:2])
            name = policy.manifest.case_id
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            _check(_file(fd, name, info) == grant.ceo_release.encode("ascii"))
    _current(policy, deployment, operation)
    return files


def require_current(stage, **bindings) -> None:
    """Dispatch only a host-owned deployment. Raw strings and pins always deny.

    No reusable permission, caller callback or snapshot escapes this boundary.
    """
    policy = _CURRENT
    if (bindings or type(policy) is not _Policy or type(stage) is not _Deployment
            or stage is not policy.deployment or type(stage.phase) is not str
            or stage.phase not in _BUILD | {"preflight", "launch"}):
        raise PermissionError("no current managed deployment")
    operation = _OPERATIONS.get(stage.phase)
    try:
        files = _admit(policy, stage, operation)
        _current(policy, stage, operation)
    except (OSError, KeyError, TypeError, AttributeError, RuntimeError, ValueError) as exc:
        raise PermissionError("managed deployment rejected") from exc
    operation(files)
