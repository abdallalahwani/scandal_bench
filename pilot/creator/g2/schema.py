"""Shared research types. Issued roles include allowed hypothetical signatures.

Data supplies a one-pass node stream followed by a fact stream. A fact is
an observation, its exact source pin and locator, and the publisher family.
The family is not a unit of independent corroboration.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
import json

from ..schema import Candidate, Edge, Node, Provenance, Role

__all__ = ["Candidate", "Edge", "Node", "Provenance", "Role", "Source",
           "partition_key", "packed"]


@dataclass(frozen=True, slots=True)
class Source:
    cutoff: str
    roles: tuple[Role, ...]
    nodes: Iterable[Node]
    facts: Iterable[tuple[Edge, Provenance, str]]
    metadata: dict


def partition_key(identifier: str) -> int:
    """Partition anchors by this integer modulo the partition count."""
    return int.from_bytes(sha256(identifier.encode("utf-8")).digest()[:4], "big") & 0x7FFFFFFF


def packed(value) -> str:
    """Canonical compact JSON text used by SQLite and private receipts."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
