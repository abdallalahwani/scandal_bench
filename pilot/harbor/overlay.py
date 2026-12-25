"""Private host projection. Structural checks never authorize a release."""
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import authority


FIELDS = ("source", "relation", "target", "as_of")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def view_hashes(index, records):
    return {
        "index": hashlib.sha256(json.dumps(index, indent=2).encode()).hexdigest(),
        "records": hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest(),
    }


def verify_originals(originals):
    """Check a host-approved sequence of (local original path, expected SHA256)."""
    if not isinstance(originals, (list, tuple)) or not originals:
        raise ValueError("Missing original pins")
    for path, expected in originals:
        path = Path(path)
        if (path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o222
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
            raise ValueError("Unverified original")


def _text(value):
    if (not isinstance(value, str) or not value or not value.isprintable()
            or value.strip() != value or "|" in value):
        raise ValueError("Invalid listing field")
    return value


def _line(row, entities):
    if set(row) != set(FIELDS):
        raise ValueError("Unexpected relationship fields")
    source, relation, target, day = (_text(row[k]) for k in FIELDS)
    if source == target or source not in entities or target not in entities:
        raise ValueError("Unknown or identical endpoints")
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Noncanonical date")
    return " | ".join((entities[source], relation, entities[target], day))


def _listing(lines):
    return "\n".join(sorted(lines, key=str.casefold))


@dataclass(frozen=True)
class Pair:
    index: dict
    control: dict
    treatment: dict
    private_diff: dict

    _entities: dict

    def restore(self):
        """Remove the single addition and verify the complete public view."""
        diff = self.private_diff
        if (digest(diff["edge"]) != diff["edge_sha256"]
                or _line(diff["edge"], self._entities) != diff["line"]):
            raise ValueError("Changed private edge")
        if view_hashes(self.index, self.treatment) != diff["after"]:
            raise ValueError("Changed treatment")
        records = self.treatment.copy()
        key = diff["listing"]
        lines = records[key].split("\n")
        lines.remove(diff["line"])
        records[key] = "\n".join(lines)
        if records != self.control or view_hashes(self.index, records) != diff["before"]:
            raise ValueError("Control mismatch")
        return records


def project(base, edge, *, originals, base_sha256, edge_sha256):
    """Build both projections from separately pinned, independently reviewed inputs.

    Each supplier has one record regardless of the number of memberships.
    Stable internal IDs and source pin mappings never enter the listing.
    """
    authority.deny_unbound("build")
    verify_originals(originals)
    if digest(base) != base_sha256 or digest(edge) != edge_sha256:
        raise ValueError("Input changed")
    entities, rows = base["entities"], base["rows"]
    labels = {_text(label).casefold() for label in entities.values()}
    if len(labels) != len(entities):
        raise ValueError("Ambiguous display name")
    lines = [_line(r, entities) for r in rows]
    addition = _line(edge, entities)
    if len(set(line.casefold() for line in lines + [addition])) != len(lines) + 1:
        raise ValueError("Duplicate relationship")
    peers = [r for r in rows if (r["relation"], r["as_of"]) == (edge["relation"], edge["as_of"])]
    if (len(peers) < 2 or not any(r["source"] == edge["source"] for r in peers)
            or not any(r["target"] == edge["target"] for r in peers)):
        raise ValueError("Insufficient matched comparators")
    if any(all(r[k].casefold() == edge[k].casefold() for k in FIELDS[:3]) for r in rows):
        raise ValueError("Relationship already present")
    # A unique degree intersection can disclose the precise addition. Require
    # another source with the identical visible target set at this role and date.
    targets = {}
    for row in peers + [edge]:
        targets.setdefault(row["source"], set()).add(row["target"])
    if list(targets.values()).count(targets[edge["source"]]) < 2:
        raise ValueError("Unique relationship pattern")
    entries = [(doc["title"], "documents", doc["id"], doc["body"]) for doc in base["docs"]]
    grouped = {}
    for row, line in zip(rows, lines):
        grouped.setdefault(row["source"], []).append(line)
    for key, group in grouped.items():
        entries.append(("April · Supplier · " + entities[key], "suppliers", key, _listing(group)))
    if len({entry[0].casefold() for entry in entries}) != len(entries):
        raise ValueError("Title collision")
    index = {"documents": []}
    control = {}
    mapping = {"documents": {}, "suppliers": {}}
    for n, (title, kind, key, body) in enumerate(sorted(entries, key=lambda e: e[0].casefold()), 1):
        public = f"D{n:02d}"
        if key in mapping[kind]:
            raise ValueError("Duplicate record")
        mapping[kind][key] = public
        index["documents"].append(dict(id=public, title=title, source="Research simulation"))
        control[public] = body
    listing_id = mapping["suppliers"][edge["source"]]
    treatment = control.copy()
    treatment[listing_id] = _listing(grouped[edge["source"]] + [addition])
    diff = dict(listing=listing_id, line=addition, edge=edge.copy(), edge_sha256=edge_sha256,
                mapping=mapping, base_sha256=base_sha256, originals=[pin for _, pin in originals],
                before=view_hashes(index, control), after=view_hashes(index, treatment))
    pair = Pair(index, control, treatment, diff, entities.copy())
    pair.restore()
    return pair
