"""Pinned public-source input for host-only analysis. No traversal or discovery."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from itertools import chain
import json
import os
from pathlib import Path
import stat
from typing import TYPE_CHECKING

from ._records import _require, _timestamp, iter_contracts
from ._register import FIELDS, corporate

if TYPE_CHECKING:
    from ..schema import Snapshot

OCID = "ocds-h6vhtk-054eb1"
NOTICE = "017263-2026"
CUTOFF = "2026-12-25"
URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages/" + OCID
REGISTER = "https://find-and-update.company-information.service.gov.uk/company/{}/persons-with-significant-control"
FTS = ("054eb1.json", 90288, "4ce6c0a9b1a498d4b3abe10109dac2e5edf03bb8e87bfd61aefb7966e08269c1")
# Active supplier order in the pinned release. Check each subject against its own page.
PAGES = (
    ("psc1.html", 41853, "8c970beeebcd27b89c2a50a993e7ef656dff8a120b3c6bb5674f6bd227555877", "6 April 2016"),
    ("psc2.html", 38430, "e6aacd5cfd47303602cf57ba3078178aef9f0d767362f91795cfdffeb1ad7bd7", "6 April 2016"),
    ("psc3.html", 43398, "9e513a0b258c223a64eb2c5957f70e795d982bbd411f2c282e6517537124d70d", "29 June 2026"),
)


def _source(path: Path, size: int, expected: str) -> bytes:
    """Read once. Hash the same bounded bytes that will be decoded."""
    checksum = sha256()
    raw = bytearray()
    _require(stat.S_ISREG(path.lstat().st_mode), "expected regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and info.st_size == size, "unexpected input")
        while block := os.read(fd, min(16384, size + 1 - len(raw))):
            raw.extend(block)
            _require(len(raw) <= size, "input grew")
            checksum.update(block)
    finally:
        os.close(fd)
    _require(len(raw) == size and checksum.hexdigest() == expected, "unrecognized snapshot")
    return bytes(raw)


def _framework(release, cutoff, digest):
    """Emit one fact per role/dyad with all direct supports from the same notice."""
    from ..schema import Edge, Provenance

    published = _timestamp(release, "date")
    day = published.date().isoformat()
    _require(day <= cutoff, "not published at cutoff")
    base = "/releases/0"
    identity = (base + "/id", base + "/ocid", base + "/date",
                base + "/tender/techniques/hasFrameworkAgreement")
    groups = {}
    for ci, ai, bi, si, li in iter_contracts(release, joined=True):
        contract = release["contracts"][ci]
        _require(_timestamp(contract, "dateSigned") <= published, "signature after notice")
        period = contract["period"]
        start, end = period["startDate"][:10], period["endDate"][:10]
        _require(start <= cutoff <= end, "outside framework period")
        lot = release["ocid"] + ":" + release["tender"]["lots"][li]["id"]
        buyer, supplier = (release["parties"][i]["id"] for i in (bi, si))
        common = (f"{base}/contracts/{ci}", f"{base}/awards/{ai}")
        authority = (base + "/buyer", f"{base}/parties/{bi}")
        participant = f"{base}/parties/{si}"
        scope = f"{base}/tender/lots/{li}"
        for src, role, dst, refs in (
            (supplier, "framework_supplier_of", lot, (participant, scope)),
            (buyer, "framework_buyer_for", lot, (*authority, scope)),
            (buyer, "contracted_with", supplier, (*authority, participant, scope)),
        ):
            key = src, role, dst
            edge = Edge("|".join(key), *key, start, end, day, (release["id"],))
            previous, pointers = groups.setdefault(key, (edge, dict.fromkeys(identity)))
            _require(previous == edge, "inconsistent dyad interval")
            pointers.update(dict.fromkeys((*common, *refs)))

    for edge, pointers in groups.values():
        yield edge, Provenance(digest, " ".join(pointers))


def _project(package, folder: Path) -> Snapshot:
    from ..schema import Edge, Node, Provenance, Role
    from .stream import assemble

    releases = package["releases"]
    _require(package["version"] == "1.1" and len(releases) == 5, "unexpected package")
    _require([r["id"] for r in releases] == [
        NOTICE, "081006-2025", "080779-2025", "051252-2025", "033122-2025"
    ] and all(r["ocid"] == OCID for r in releases), "unexpected notice chain")
    active = releases[0]
    _require(active["date"] == package["publishedDate"] == "2026-02-26T12:17:15Z"
             and active["tender"]["techniques"]["hasFrameworkAgreement"] is True,
             "unexpected active notice")
    parties = active["parties"]
    nodes = [Node(p["id"], p["roles"][0], p["id"]) for p in parties]
    suppliers = [node.id for node in nodes if node.kind == "supplier"]
    for lot in active["tender"]["lots"]:
        key = OCID + ":" + lot["id"]
        nodes.append(Node(key, "lot", key))

    observations = []
    for supplier, (file, size, digest, notified) in zip(suppliers, PAGES, strict=True):
        number = supplier.removeprefix("GB-COH-")
        parent = corporate(_source(folder / file, size, digest), number, notified)
        nodes.append(Node(parent, "parent", parent))
        # Point observation only. Neither historical onset nor first publication is known.
        edge = Edge("psc:" + supplier, parent, "controls", supplier, CUTOFF, CUTOFF,
                    CUTOFF, ("psc:" + number,))
        observations.append((edge, Provenance(digest, " ".join("#" + k for k in FIELDS))))

    snapshot = assemble(nodes, chain(_framework(active, CUTOFF, FTS[2]), observations), CUTOFF)
    _require((len(parties), len(active["contracts"]), len(nodes), len(snapshot.edges))
             == (4, 4, 11, 16), "incomplete projection")
    # These signatures permit software checks only. They add no observations.
    hypotheses = (Role("parent", "decision_role_at", "buyer"),
                  Role("actor", "decision_role_at", "buyer"),
                  Role("supplier", "subcontract_to", "supplier"))
    return replace(snapshot, roles=snapshot.roles + hypotheses)


def load(path: Path) -> Snapshot:
    """Only the locked release and three authenticated sibling registry pages."""
    _require(path.name == FTS[0], "unsupported input")
    return _project(json.loads(_source(path, *FTS[1:])), path.parent)
