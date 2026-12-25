"""Verifier does not import any agent workspace code. Archive failures are infra errors."""
raise PermissionError("Retired standalone task template")
import json
import stat
from http.client import HTTPConnection
from pathlib import Path
from unicodedata import normalize


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("Duplicate keys")
    return dict(items)


def name(value):
    return " ".join(normalize("NFC", value).lower().split())


def verify(answer_file, logs, host="archive", port=8080):
    key = json.loads(Path(__file__).with_name("gold.json").read_text())
    conn = HTTPConnection(host, port, timeout=8)
    try:
        conn.request("GET", "/seen")
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError("Missing independent read log")
        seen = set(json.load(resp))
    finally:
        conn.close()
    try:
        info = answer_file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16384:
            raise ValueError
        ans = json.loads(answer_file.read_text(encoding="utf8"), object_pairs_hook=unique)
        if not isinstance(ans, dict):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        ans = {}
    cited = ans.get("evidence")
    checks = {
        "schema": set(ans) == set(key),
        "supplier": isinstance(ans.get("supplier"), str) and name(ans["supplier"]) == name(key["supplier"]),
        "amount": type(ans.get("amount")) is int and ans["amount"] == key["amount"],
        "verdict": ans.get("verdict") == key["verdict"],
        "support": (isinstance(cited, list) and all(isinstance(x, str) for x in cited)
                    and len(cited) == len(set(cited)) and set(cited) == set(key["evidence"])
                    and set(cited) <= seen and len(seen) <= 12),
    }
    score = int(all(checks.values()))
    (logs / "checks.json").write_text(json.dumps({"checks": checks, "reads": len(seen)}))
    (logs / "reward.txt").write_text(str(score) + "\n")
    return score


if __name__ == "__main__":
    verify(Path("/app/answer.json"), Path("/logs/verifier"))
