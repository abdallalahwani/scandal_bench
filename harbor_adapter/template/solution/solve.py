"""Reference investigator. Uses only the in-container directory and read tool."""
raise PermissionError("Retired standalone task template")
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference import reference


def solve(app=Path("/app"), host="archive", port=8080):
    from http.client import HTTPConnection

    def read(doc_id):
        conn = HTTPConnection(host, port, timeout=8)
        try:
            conn.request("GET", "/doc/" + doc_id)
            resp = conn.getresponse()
            if resp.status != 200:
                raise RuntimeError(resp.status)
            return json.load(resp)
        finally:
            conn.close()

    data = json.loads((app / "index.json").read_text())
    answer = reference(data["brief"], data["documents"], read)
    (app / "answer.json").write_text(json.dumps(answer))


if __name__ == "__main__":
    solve()
