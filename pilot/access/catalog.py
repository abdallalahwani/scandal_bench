"""Private static comparison of supplied supplier views; never stage with the reader."""
import json
from collections import Counter

from .read import directory, search_output


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_catalog(*, index, control_index, records, control, documents, rows,
                  entities, supplier_keys, edge):
    """Check rendered artifacts against separately authenticated, host-pinned inputs.

    supplier_keys is the verified snapshot crosswalk, not a name match or a mapping
    inferred from either view. Neither record dictionary is modified.
    """
    _require(type(index) is bytes and type(control_index) is bytes and index == control_index,
             "Free inventories differ")
    catalog = directory(index)
    _require(index == json.dumps({"documents": catalog}, indent=2).encode(),
             "Unexpected metadata encoding")
    sources = {row["source"] for row in rows}
    targets = {row["target"] for row in rows}
    suppliers = set(supplier_keys.values())
    _require(set(supplier_keys) == sources and
             all(supplier_keys.get(key) == key for key in suppliers), "Unresolved identity")
    _require(edge["source"] in suppliers and edge["target"] in targets,
             "Expected existing canonical endpoints")
    _require(sources.isdisjoint(targets) and (sources | targets) <= entities.keys(),
             "Unknown or ambiguous endpoint")
    labels = [entities[key] for key in suppliers | targets]
    _require(len({label.casefold() for label in labels}) == len(labels),
             "Ambiguous endpoint labels")
    _require(all(set(row) == {"source", "relation", "target", "as_of"} and
                 (row["relation"], row["as_of"]) == (edge["relation"], edge["as_of"])
                 for row in [*rows, edge]), "Unexpected fields, role or date")

    # Count linked pairs before looking at either rendering. Reject duplicates
    # even when two different source IDs refer to the same organization.
    pairs = Counter((supplier_keys[row["source"]], row["target"]) for row in rows)
    addition = edge["source"], edge["target"]
    _require(all(n == 1 for n in pairs.values()) and addition not in pairs,
             "Duplicate membership")
    titles = {"April · Supplier · " + entities[key]: key for key in suppliers}
    excerpts = {doc["title"]: doc["body"] for doc in documents}
    ordered = sorted([*excerpts, *titles], key=str.casefold)
    _require(len({title.casefold() for title in ordered}) == len(documents) + len(suppliers),
             "Duplicate title")
    _require(len(catalog) == len(ordered) and
             set(records) == set(control) == {item["id"] for item in catalog},
             "Incomplete or padded catalog")

    for number, (item, title) in enumerate(zip(catalog, ordered, strict=True), 1):
        key = f"D{number:02d}"
        _require(item == {"id": key, "title": title, "source": "Research simulation"},
                 "Unexpected title, source or ID")
        if title in excerpts:
            _require(records[key] == control[key] == excerpts[title], "Changed excerpt")
            continue

        supplier = titles[title]
        query = entities[supplier]
        result = search_output(index, query)
        _require(result == search_output(control_index, query) and item in directory(result),
                 "Supplier missing from free search")
        expected = Counter((query, edge["relation"], entities[lot], edge["as_of"])
                           for source, lot in pairs if source == supplier)
        for view, added in ((control, False), (records, supplier == addition[0])):
            lines = view[key].split("\n")
            _require(lines == sorted(lines, key=str.casefold), "Membership order changed")
            if added:
                extra = (query, edge["relation"], entities[addition[1]], edge["as_of"])
                expected[extra] += 1
                restored = [line for line in lines if line != " | ".join(extra)]
                _require("\n".join(restored) == control[key], "Reversal mismatch")
            _require(Counter(tuple(line.split(" | ")) for line in lines) == expected,
                     "Missing, altered or unexpected membership")
