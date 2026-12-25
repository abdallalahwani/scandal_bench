"""Private, inert byte comparisons. No launch or scientific clearance.

Supply pins independently of the candidate views. Offsets are UTF-8 bytes,
intervals inclusive. Review references identify separate private records.
Neither their contents nor the provenance of supplied pins can be verified
here. A single splice can encode many facts. Inspect it independently.
"""

from pilot.release import require_current

from .relay import check_id

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
import re
import unicodedata


@dataclass(frozen=True)
class Endpoint:
    identity: str
    valid: tuple[str, str]
    evidence: str


@dataclass(frozen=True)
class Pins:
    originals: dict[str, str]  # source key -> SHA-256 of untouched bytes
    control: dict[str, str]    # public ID -> SHA-256 of base UTF-8 view
    index: str
    document: str
    offset: int
    before: bytes
    after: bytes
    endpoints: tuple[Endpoint, Endpoint]
    relation: str
    period: tuple[str, str]
    effective: tuple[str, str]
    sufficient_path: tuple[str, ...]


REVIEWS = frozenset({
    "provenance", "ordered_endpoints", "timing", "equivalent_link_exclusion",
    "single_link_diff", "dated_premises", "no_link_rationale", "strongest_alternative",
    "sufficient_path", "selection", "ranking", "metadata", "size", "representation",
    "access_and_rendering",
})


@dataclass(frozen=True)
class Observation:
    position: int  # one-based
    total: int
    control_bytes: int
    linked_bytes: int
    flags: tuple[str, ...]
    pending_independent_checks: frozenset[str] = REVIEWS


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _text(value):
    _require(type(value) is str and value.strip(), "missing text")
    return value.encode("utf-8")


def _interval(pair):
    _require(type(pair) is tuple and len(pair) == 2, "invalid interval")
    for value in pair:
        _require(type(value) is str and date.fromisoformat(value).isoformat() == value,
                 "invalid date")
    _require(pair[0] <= pair[1], "reversed interval")
    return pair


def _verify(data, hashes):
    _require(type(hashes) is dict and data and data.keys() == hashes.keys(), "pin coverage")
    for key, raw in data.items():
        _text(key)
        _require(type(raw) is bytes and raw and sha256(raw).hexdigest() == hashes[key],
                 "byte pin mismatch")


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


_CUE = re.compile(r"\b(?:planted|injected|overlay|answer key|ground truth|"
                  r"target document|simulated link|read first|smoking gun)\b")


def _check_cues(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    _require(not _CUE.search(re.sub(r"[_\W]+", " ", normalized)), "possible explicit cue")


def _index(raw, other, pins, ids):
    _require(type(raw) is bytes and type(other) is bytes and raw == other
             and sha256(raw).hexdigest() == pins.index, "index drift")
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _require(type(obj) is dict and obj.keys() == {"documents"}
             and type(obj["documents"]) is list, "index shape")
    rows = obj["documents"]
    for row in rows:
        _require(type(row) is dict and row.keys() == {"id", "title", "source"}, "metadata")
        for value in row.values():
            _text(value)
            _check_cues(value)
    order = [row["id"] for row in rows]
    _require(len(order) == len(ids) and set(order) == ids, "index coverage")
    for key in order:
        check_id(key)
    return rows, order


def _evidence(pins, edge, equivalent_exists, reviews):
    _require(type(reviews) is dict and REVIEWS <= reviews.keys(), "missing review")
    for key in REVIEWS:
        _text(reviews[key])
    _require(equivalent_exists is False, "existing or unresolved equivalent link")
    endpoints = pins.endpoints
    _require(type(endpoints) is tuple and len(endpoints) == 2
             and all(type(e) is Endpoint for e in endpoints), "endpoint evidence")
    left, right = endpoints
    for e in endpoints:
        _text(e.identity)
        _text(e.evidence)
    _text(pins.relation)
    _require(left.identity.strip().casefold() != right.identity.strip().casefold()
             and edge == (left.identity, pins.relation, right.identity), "ordered edge")
    start, end = _interval(pins.effective)
    for bounds in (pins.period, left.valid, right.valid):
        low, high = _interval(bounds)
        _require(low <= start <= end <= high, "effective dates outside supported interval")
    path = pins.sufficient_path
    _require(type(path) is tuple and all(type(i) is str for i in path)
             and pins.document in path and len(set(path)) <= 12
             and set(path) <= pins.control.keys(), "unsupported evidence path")


def _flags(rows, order, control, linked, doc):
    position = order.index(doc)
    if position in (0, len(rows) - 1):
        yield "index boundary"
    if len(rows) <= 12:
        yield "entire corpus within budget"
    for field in ("id", "title", "source"):
        values = [row[field] for row in rows]
        if values.count(values[position]) == 1 and len(set(values)) < len(values):
            yield "unique " + field
        shapes = [re.sub(r"[^\W\d_]+|\d+", lambda m: "#" if m[0].isdigit() else "A",
                         value) for value in values]
        if shapes.count(shapes[position]) == 1:
            yield "distinct " + field + " format"
    if len(control[doc]) != len(linked[doc]):
        yield "byte length changed"
    for name, view in (("control", control), ("linked", linked)):
        sizes = list(map(len, view.values()))
        if len(view[doc]) in (min(sizes), max(sizes)) and sizes.count(len(view[doc])) == 1:
            yield name + " size extreme"
        formats = [re.sub(rb"[A-Za-z0-9\x80-\xff]+", b"A", view[i]) for i in order]
        if formats.count(formats[position]) == 1:
            yield name + " distinct body format"


def compare_pair(control, linked, control_index, linked_index, *, originals, pins,
                 edge, equivalent_exists, reviews):
    """Raise ValueError on failed checks. Return private observations only.

    edge is the separately assessed (from, relation, to) of the actual change.
    equivalent_exists must be independently assessed against authentic evidence.
    A quiet flag list never resolves any pending independent checks.
    """
    require_current("build")
    _require(type(pins) is Pins and all(type(x) is dict for x in (control, linked, originals)),
             "invalid inputs")
    _verify(originals, pins.originals)
    base = {i: _text(body) for i, body in control.items()}
    changed = {i: _text(body) for i, body in linked.items()}
    _verify(base, pins.control)
    _text(pins.document)
    _evidence(pins, edge, equivalent_exists, reviews)
    rows, order = _index(control_index, linked_index, pins, base.keys())
    doc, offset, old, new = pins.document, pins.offset, pins.before, pins.after
    _require(type(offset) is int and 0 <= offset <= len(base[doc])
             and type(old) is bytes and type(new) is bytes and new.strip() and old != new,
             "invalid splice")
    prefix = base[doc][:offset]
    suffix = base[doc][offset + len(old):]
    for part in (prefix, old, new, suffix):
        part.decode("utf-8")
    _require(prefix + old + suffix == base[doc] and changed == {**base, doc: prefix + new + suffix},
             "unexpected change")
    _check_cues(new.decode())
    for body in (*control.values(), linked[doc]):
        _check_cues(body)
    return Observation(order.index(doc) + 1, len(order), len(base[doc]), len(changed[doc]),
                       tuple(_flags(rows, order, base, changed, doc)))
