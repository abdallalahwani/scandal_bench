"""Bounded private serialization. Never write a partial record."""
import json


def json_line(record: dict, *, max_bytes: int = 65536, allow_tuples=False) -> bytes:
    """Encode one record, rejecting overflow and ambiguous JSON conversions."""
    if type(record) is not dict or type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("expected a record and positive byte limit")

    # Count a lower bound first. Reject huge strings and repeated references
    # before the encoder attempts a large allocation.
    remaining = max_bytes - 1

    def visit(value, depth):
        nonlocal remaining
        kind = type(value)
        remaining -= len(value) + 2 if kind is str else 1
        if depth > 32 or remaining < 0:
            raise ValueError("explanation exceeds record bounds")
        if kind is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError("expected a string key")
                visit(key, depth + 1)
                visit(item, depth + 1)
        elif kind is list or (allow_tuples and kind is tuple):
            for item in value:
                visit(item, depth + 1)
        elif kind not in (str, int, float, bool, type(None)):
            raise ValueError("expected JSON values")

    visit(record, 0)
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, allow_nan=False,
                               separators=(",", ":"))
    result = bytearray()
    for part in encoder.iterencode(record):
        result.extend(part.encode("utf-8"))
        if len(result) >= max_bytes:
            raise ValueError("explanation exceeds byte limit")
    result.append(10)
    return bytes(result)
