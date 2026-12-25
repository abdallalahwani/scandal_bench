"""Validate a single release and resolve only explicitly referenced relationships."""

from collections.abc import Iterator
from datetime import datetime
import re


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _field(record, key):
    _require(isinstance(record, dict) and key in record, f"missing {key}")
    return record[key]


def _string(value):
    _require(isinstance(value, str) and value.strip(), "expected nonblank string")
    return value


def _id(record):
    return _string(_field(record, "id"))


def _index(record, key):
    items = _field(record, key)
    _require(isinstance(items, list) and 1 <= len(items) <= 256, f"invalid {key} list")
    index = {_id(item): i for i, item in enumerate(items)}
    _require(len(index) == len(items), f"duplicate {key} ID")
    return items, index


def _one(record, key):
    values = _field(record, key)
    _require(isinstance(values, list) and len(values) == 1, f"expected one {key} entry")
    return values[0]


def _timestamp(record, key):
    text = _string(_field(record, key))
    _require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", text),
             f"invalid UTC timestamp for {key}")
    return datetime.fromisoformat(text)


def iter_contracts(release: dict, *, joined: bool = False) -> Iterator[tuple[int, int, int, int, int]]:
    """Yield zero-based contract, award, buyer, supplier and lot indices in contract order."""
    parties, party_ids = _index(release, "parties")
    buyer = _id(_field(release, "buyer"))
    _require(buyer in party_ids, "unknown buyer")
    aliases = set(party_ids)
    for party in parties:
        pid = _id(party)
        _string(_field(party, "name"))
        identifier = _field(party, "identifier")
        scheme = "GB-COH" if joined and pid != buyer else "GB-PPON"
        _require(_field(identifier, "scheme") == scheme
                 and pid == scheme + "-" + _id(identifier), "inconsistent party identifier")
        if scheme == "GB-COH":
            alternate = _one(party, "additionalIdentifiers")
            alias = "GB-PPON-" + _id(alternate)
            _require(_field(alternate, "scheme") == "GB-PPON" and alias not in aliases,
                     "ambiguous supplier alias")
            aliases.add(alias)
        _require(_one(party, "roles") == ("buyer" if pid == buyer else "supplier"),
                 "inconsistent party role")

    _, lots = _index(_field(release, "tender"), "lots")
    awards, award_ids = _index(release, "awards")
    contracts, _ = _index(release, "contracts")
    pairs = []
    by_award = []
    for award in awards:
        _require(_field(award, "status") == "active", "inactive award")
        members = _field(award, "suppliers")
        _require(isinstance(members, list) and 1 <= len(members) <= (2 if joined else 1),
                 "unexpected supplier count")
        lot = _string(_one(award, "relatedLots"))
        _require(lot in lots, "unknown lot")
        linked = []
        for member in members:
            supplier = _id(member)
            _require(supplier in party_ids and supplier != buyer, "invalid supplier")
            linked.append((party_ids[supplier], lots[lot]))
        pairs.extend(linked)
        by_award.append(linked)
    _require(len(set(pairs)) == len(pairs), "duplicate supplier and lot")
    _require(len({supplier for supplier, _ in pairs}) == len(parties) - 1, "unused supplier")

    used = set()
    resolved = []
    for i, contract in enumerate(contracts):
        _require(_field(contract, "status") == "active", "inactive contract")
        aid = _string(_field(contract, "awardID"))
        _require(aid in award_ids and aid not in used, "unknown or reused award")
        used.add(aid)
        period = _field(contract, "period")
        _require(_timestamp(contract, "dateSigned") <= _timestamp(period, "startDate")
                 <= _timestamp(period, "endDate"), "invalid contract chronology")
        j = award_ids[aid]
        resolved.extend((i, j, party_ids[buyer], *pair) for pair in by_award[j])
    _require(len(used) == len(awards), "unused award")
    yield from resolved
