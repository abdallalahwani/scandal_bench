"""Plain text for the private host. Never interpret source strings as markup."""
import json
import unicodedata

MAX_BYTES = 262144


def quote(value: str) -> str:
    """One reversible string, with no terminal, line or direction controls."""
    if type(value) is not str or len(value) > MAX_BYTES:
        raise ValueError("expected bounded text")
    value.encode("utf-8", "strict")
    return "".join(
        json.dumps(ch, ensure_ascii=True)[1:-1]
        if unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} else ch
        for ch in json.dumps(value, ensure_ascii=False)
    )


def bounded(lines, *, max_bytes: int = MAX_BYTES) -> str:
    """Consume a line at a time and refuse the entire report on overflow."""
    if type(max_bytes) is not int or not 1 <= max_bytes <= 40 * MAX_BYTES + 65536:
        raise ValueError("invalid byte limit")
    result = bytearray()
    for line in lines:
        if (type(line) is not str or len(line) >= max_bytes - len(result)
                or "\r" in line or "\n" in line):
            raise ValueError("invalid or oversized line")
        data = line.encode("utf-8")
        if len(data) >= max_bytes - len(result):
            raise ValueError("report exceeds byte limit")
        result.extend(data)
        result.append(10)
    return result.decode("utf-8")
