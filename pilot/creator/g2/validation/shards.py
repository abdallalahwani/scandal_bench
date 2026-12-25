"""Streaming reconciliation of independently measured input partitions."""

from itertools import zip_longest
import re


def _rows(stream):
    if isinstance(stream, (str, bytes, bytearray)):
        raise ValueError("expected an iterable of tuples")
    try:
        return iter(stream)
    except TypeError as exc:
        raise ValueError("expected an iterable of tuples") from exc


def _validate(row, size):
    if type(row) is not tuple or len(row) != size:
        raise ValueError("invalid shard row")
    if type(row[0]) is not str or not row[0].strip():
        raise ValueError("invalid shard key")
    if any(type(n) is not int or n < 0 for n in row[1:-1]):
        raise ValueError("invalid shard count")
    if type(row[-1]) is not str or not re.fullmatch(r"[0-9a-f]{64}", row[-1]):
        raise ValueError("invalid SHA-256 digest")


def verify_shards(expected, actual):
    """Compare strictly increasing key streams in constant auxiliary row space.

    Expected tuples contain key, input count, input SHA-256. Actual tuples
    contain key, examined, retained, excluded, skipped, input SHA-256.
    Digests are lowercase hex over the same input domain, including exclusions.
    Callers independently compute and authenticate them. This checks agreement
    only and cannot detect a partition omitted from both streams.
    """
    totals = dict(partitions=0, examined=0, retained=0, excluded=0)
    previous = None
    for reference, observed in zip_longest(_rows(expected), _rows(actual)):
        _validate(reference, 3)
        _validate(observed, 6)
        key, count, digest = reference
        found, examined, retained, excluded, skipped, measured = observed
        if key != found or (previous is not None and key <= previous):
            raise ValueError("mismatched, repeated or unordered shard key")
        if digest != measured or count != examined:
            raise ValueError("input digest or count mismatch")
        if skipped or retained + excluded != examined:
            raise ValueError("skipped or unaccounted input")
        totals["partitions"] += 1
        totals["examined"] += examined
        totals["retained"] += retained
        totals["excluded"] += excluded
        previous = key
    return totals
