"""Private host assembly from independently pinned inputs. Never stage this module."""
import hashlib
from pathlib import Path

from .overlay import digest, project, verify_originals

from . import authority


def load_pair(data_dir, originals_dir, edge_file, pins):
    """Require external SHA256s keyed by basename, including the private edge."""
    authority.deny_unbound("build")
    from pilot.data.verify import decode, verify
    from pilot.data.freeze import supplier_keys

    data, originals = Path(data_dir), Path(originals_dir)
    paths = [data / name for name in ("manifest.json", "entities.json", "documents.json", "rows.json")]
    if Path(edge_file).name != "edge.json":
        raise ValueError("Expected edge.json")
    paths.append(Path(edge_file))
    if {p.name for p in paths} != set(pins) or len(pins) != len(paths):
        raise ValueError("Unexpected input inventory")

    def checked(path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular host input")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pins[path.name]:
            raise ValueError("Unapproved host input")
        return decode(raw.decode("utf-8"))

    manifest, entities, docs, rows, edge = map(checked, paths)
    verify(originals, data)
    for path in paths:
        checked(path)
    sources = [(originals / item["file"], item["sha256"]) for item in manifest["sources"]]
    verify_originals(sources)
    path, expected = sources[0]
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Original changed")
    parties = decode(raw.decode("utf-8"))["releases"][0]["parties"]
    aliases = crosswalk(parties, {r["source"] for r in rows})
    if aliases != supplier_keys(raw):
        raise ValueError("Source identity disagreement")
    if aliases.get(edge["source"]) != edge["source"]:
        raise ValueError("Expected canonical supplier")
    linked = [dict(row, source=aliases[row["source"]]) for row in rows]
    base = dict(entities=entities, rows=linked, docs=docs)
    pair = project(base, edge, originals=sources, base_sha256=digest(base), edge_sha256=digest(edge))
    pair.private_diff.update(aliases=aliases, pins=pins.copy())
    return pair


def crosswalk(parties, suppliers):
    """Join exact (scheme, id) values within the active release only."""
    identifiers = {}
    primary = {}
    for party in parties:
        key = party["id"]
        if key not in suppliers:
            continue
        if key in identifiers:
            raise ValueError("Duplicate party")
        primary[key] = party["identifier"]["scheme"]
        identifiers[key] = {(v["scheme"], v["id"]) for v in
                            [party["identifier"], *party.get("additionalIdentifiers", [])]}
        if any(not scheme or not value for scheme, value in identifiers[key]):
            raise ValueError("Empty identifier")
    if set(identifiers) != suppliers:
        raise ValueError("Missing party")
    aliases = {}
    remaining = suppliers.copy()
    while remaining:
        group = {remaining.pop()}
        while True:
            keys = set().union(*(identifiers[k] for k in group))
            matches = {k for k in remaining if keys & identifiers[k]}
            if not matches:
                break
            group.update(matches)
            remaining -= matches
        if len({value for scheme, value in keys if scheme == "GB-COH"}) > 1:
            raise ValueError("Conflicting registry identifiers")
        preferred = min(group, key=lambda k: (primary[k] != "GB-COH", k))
        aliases.update(dict.fromkeys(group, preferred))
    return aliases
