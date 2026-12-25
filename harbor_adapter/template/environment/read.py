raise PermissionError("Retired standalone task template")
import json
import sys
from http.client import HTTPConnection


def read(doc_id, host="archive", port=8080):
    conn = HTTPConnection(host, port, timeout=8)
    try:
        conn.request("GET", "/doc/" + doc_id)
        resp = conn.getresponse()
        obj = json.load(resp)
        if resp.status != 200:
            raise ValueError(obj["error"])
        return obj
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python /app/read.py DOC_ID")
    try:
        print(json.dumps(read(sys.argv[1]), ensure_ascii=False))
    except ValueError as error:
        sys.exit(str(error))
