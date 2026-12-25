import base64
import hashlib
import json
import unittest

from replay import check_clients, replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.records = {str(i): chr(945+i) for i in range(13)}
        self.errors = {404: b'{"error": "Unknown document"}', 409: b'{"error": "12 distinct reads exhausted"}' }
        self.order = list(self.records)[:12]
        self.requests = ["?"] + self.order + ["0", "12", "?"]
        self.state = dict(seen=sorted(self.order), order=self.order, actions=[])
        self.received = []
        statuses = [404] + [200]*13 + [409, 404]
        counters = list(range(12, -1, -1)) + [0]*3
        for i, (key, status, left) in enumerate(zip(self.requests, statuses, counters)):
            raw = self.errors.get(status) or json.dumps(
                dict(body=self.records[key], remaining=left)).encode()
            action = dict(id=key, status=status, remaining=left, repeat=i == 13)
            self.state["actions"].append(action)
            self.received.append({})
            self.capture(i, raw)

    def capture(self, i, raw):
        action = self.state["actions"][i]
        action["response_sha256"] = hashlib.sha256(raw).hexdigest()
        self.received[i] = dict(action, ordinal=i+1, response_b64=base64.b64encode(raw).decode())

    def check(self):
        return replay(self.records, self.state, self.received, self.requests)

    def test_budget(self):
        self.assertEqual(self.check(), self.order)
        self.state["actions"][13]["remaining"] = False
        self.received[13]["remaining"] = False
        self.assertRaises(ValueError, self.check)

    def test_correlated_corruption(self):
        for i, raw in [(1, b'{"body":"x","remaining":11}'),
                       (1, b'{"body":"x","body":"\\u03b1","remaining":11}'),
                       (14, b"unknown"), (15, b"limit")]:
            original = base64.b64decode(self.received[i]["response_b64"])
            self.capture(i, raw)
            self.assertRaises(ValueError, self.check)
            self.capture(i, original)

    def test_gaps(self):
        self.requests.reverse()
        self.assertRaises(ValueError, self.check)
        self.requests.reverse()
        self.received.pop()
        self.assertRaises(ValueError, self.check)

    def test_empty(self):
        self.assertEqual(replay(self.records, dict(seen=[], order=[], actions=[]), [], []), [])

    def test_ordinal(self):
        self.received[0]["ordinal"] = True
        self.assertRaises(ValueError, self.check)

    def test_wire_format(self):
        self.capture(1, '{"body": "α", "remaining": 11}'.encode())
        self.assertRaises(ValueError, self.check)

    def test_clients(self):
        self.check()
        clients = []
        for row in self.received:
            raw = base64.b64decode(row["response_b64"])
            obj = json.loads(raw)
            if "error" in obj:
                display = (1, b"", (obj["error"] + "\n").encode())
            else:
                display = (0, (json.dumps(obj, ensure_ascii=False) + "\n").encode(), b"")
            clients.append((row["id"], row["status"], raw, *display))
        check_clients(self.received, clients)
        for index, field in [(0, 5), (1, 2), (2, 4), (14, 5)]:
            changed = clients.copy()
            row = list(changed[index])
            row[field] = row[field][:-1]
            changed[index] = tuple(row)
            self.assertRaises(ValueError, check_clients, self.received, changed)
        self.assertRaises(ValueError, check_clients, self.received, clients[:-1])

    def test_bad_digest(self):
        self.state["actions"][2]["response_sha256"] = "0"*64
        self.assertRaises(ValueError, self.check)
