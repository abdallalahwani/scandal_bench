"""Host-only structural checks on parsed views and ordered edge lists.

Reject duplicate object keys at ingestion. Supply independently reviewed control
data, endpoint IDs, date and approvals. These checks cannot authenticate sources,
authenticate the ID-to-label mapping, establish substantive comparability or plausibility,
or clear a pilot. The provisional interface compares strings as exact UTF-8.
"""
import json
import re
from collections import Counter
from datetime import date


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _text(value):
    return type(value) is str and bool(value.strip())


def _row(value):
    return _text(value) and value.splitlines() == [value]


def _view(pair):
    _check(type(pair) is tuple and len(pair) == 2, "expected index and records")
    index, records = pair
    _check(type(index) is dict and index.keys() == {"documents"}
           and type(index["documents"]) is list, "invalid index")
    ids = set()
    for doc in index["documents"]:
        _check(type(doc) is dict and doc.keys() == {"id", "title", "source"}
               and all(map(_text, doc.values())), "invalid metadata")
        key = doc["id"]
        _check(re.fullmatch(r"D(?:0[1-9]|[1-9][0-9]+)", key)
               and key not in ids, "invalid or repeated document ID")
        ids.add(key)
    _check(type(records) is dict and records.keys() == ids
           and all(type(body) is str for body in records.values()), "invalid records")
    return index, records


def _field(value):
    return _row(value) and value.isprintable() and value == value.strip() and "|" not in value


def verify_views(control, treatment, listing_id, approved_row, approved_edge, entities):
    """Bind approval to independently supplied endpoint labels and edge.

    Both listings use casefold order and LF separators without a final LF.
    Pass the same approved edge to verify_edges for the graph checks.
    """
    _check(type(entities) is dict and all(map(_field, entities))
           and all(map(_field, entities.values()))
           and len({v.casefold() for v in entities.values()}) == len(entities),
           "invalid or ambiguous labels")
    source, relation, target, day = _edge(approved_edge, entities)
    rendered = f"{entities[source]} | {relation} | {entities[target]} | {day}"
    _check(_field(relation) and _row(approved_row) and approved_row == rendered,
           "row does not match approved edge")
    index, base = _view(control)
    other, changed = _view(treatment)
    _check(json.dumps(index, indent=2).encode() == json.dumps(other, indent=2).encode(),
           "metadata or order changed")
    _check(type(listing_id) is str and listing_id in base,
           "invalid listing or row approval")
    for key, body in base.items():
        if key != listing_id:
            _check(body.encode() == changed[key].encode(), "other record changed")

    lines = changed[listing_id].split("\n")
    keys = [line.casefold() for line in lines]
    _check(all(map(_row, lines)) and keys == sorted(set(keys)),
           "invalid line, duplicate or noncanonical order")
    _check(approved_row in lines, "missing approved row")
    lines.remove(approved_row)
    _check(lines and "\n".join(lines).encode() == base[listing_id].encode(),
           "listing does not reverse exactly")


def _date(value):
    _check(type(value) is str and date.fromisoformat(value).isoformat() == value,
           "expected ISO calendar date")


def _edge(edge, ids):
    _check(type(edge) is dict and edge.keys() == {"source", "relation", "target", "as_of"}
           and all(map(_row, edge.values())), "invalid edge")
    source, target = edge["source"], edge["target"]
    _check(source in ids and target in ids and source != target, "invalid endpoints")
    _date(edge["as_of"])
    return source, edge["relation"], target, edge["as_of"]


def verify_edges(control, treatment, approved_edge, verified_ids, pinned_date):
    """Check one approved insertion into an independently authenticated edge list.

    Count outgoing and incoming rows in the treatment relation on the pinned
    date. Only the inserted edge must share its degree pair with another row.
    This screens one structural shortcut and cannot establish naturalness.
    """
    _check(type(verified_ids) in (set, frozenset) and all(map(_row, verified_ids)),
           "expected verified ID set")
    _check(type(control) is list and type(treatment) is list, "expected edge lists")
    _date(pinned_date)
    extra = _edge(approved_edge, verified_ids)
    _check(extra[3] == pinned_date, "approval date mismatch")
    base = [_edge(edge, verified_ids) for edge in control]
    changed = [_edge(edge, verified_ids) for edge in treatment]
    _check(len(set(changed)) == len(changed) and extra in changed, "duplicate or missing edge")
    changed.remove(extra)
    _check(changed == base, "other edge changes")
    peers = [(s, t) for s, rel, t, when in base
             if rel == extra[1] and when == pinned_date]
    _check(len(peers) >= 2, "insufficient comparable edges")
    outgoing = Counter(s for s, _ in peers)
    incoming = Counter(t for _, t in peers)
    outgoing[extra[0]] += 1
    incoming[extra[2]] += 1
    signature = outgoing[extra[0]], incoming[extra[2]]
    _check(any((outgoing[s], incoming[t]) == signature for s, t in peers),
           "unique inserted degree pair")
