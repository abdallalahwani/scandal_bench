"""Deterministic path weights and controls. Numeric state is per group."""
from fractions import Fraction
from hashlib import sha256
from math import prod
import json


def wire(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def priority(seed, a, role, b):
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("seed must be uint64")
    raw = wire([seed, a, role, b]).encode("ascii")
    return int.from_bytes(sha256(raw).digest()[:6], "big")


def weight(degrees):
    """One contribution per distinct ordered intermediate tuple."""
    if not degrees or any(type(x) is not int or x < 2 for x in degrees):
        raise ValueError("each interior node must have two distinct neighbors")
    return Fraction(1, prod(degrees))


def encode(value):
    """Keep large integer limbs independent of SQLite numeric affinity."""
    return f"{value.numerator:x}/{value.denominator:x}"


def decode(text):
    a, b = text.split("/")
    return Fraction(int(a, 16), int(b, 16))


def contrast(value, twice_others, count):
    """Round only after exact subtraction. Peer sums use twice each dyad mean."""
    if not count:
        return None, None
    mean = twice_others / (2 * count)
    return float(mean), float(value - mean)
