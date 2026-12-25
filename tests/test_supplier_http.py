"""Exercise the practice server over actual loopback HTTP, using no external services."""
import http.client
import json
import threading
import unittest
from unittest.mock import patch

from investigation.server import Desk, LIMIT, VARIANTS


class PracticeTests(unittest.TestCase):
    def setUp(self):
        self.server = Desk()
        self.addCleanup(self.server.server_close)
        t = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.server.shutdown)
        self.cookie = ""

    def call(self, path, data=None, status=200):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = None if data is None else json.dumps(data)
            conn.request("GET" if data is None else "POST", path, body,
                         {"Cookie": self.cookie, "Content-Type": "application/json"})
            resp = conn.getresponse()
            if resp.getheader("Set-Cookie"):
                self.cookie = resp.getheader("Set-Cookie").split(";")[0]
            raw = resp.read()
            self.assertEqual(resp.status, status, raw[:150])
            return json.loads(raw)
        finally:
            conn.close()

    def test_four_cases_with_hidden_key_and_one_attempt(self):
        from investigation.cases import build
        with patch("investigation.server.build", wraps=build) as factory:
            for _ in VARIANTS:
                start = self.call("/api/start")
                self.assertEqual(set(start), {"brief", "limit", "documents"})
                for doc in start["documents"]:
                    self.assertEqual(set(doc), {"id", "title", "source"})
                # Test harness only. Clients have no route to this key before grading.
                truth = self.server.sessions[self.cookie.split("=")[1]]["case"]["truth"]
                self.assertLessEqual(len(truth["evidence"]), LIMIT)
                for ref in truth["evidence"]:
                    doc = self.call("/api/read", {"id": ref})
                    self.assertEqual(set(doc), {"id", "title", "source", "body", "remaining"})
                answer = {k: truth[k] for k in ("verdict", "supplier", "amount", "evidence")}
                result = self.call("/api/submit", answer)
                self.assertTrue(result["passed"], result)
                self.call("/api/submit", answer, 409)
                self.call("/api/read", {"id": truth["evidence"][0]}, 409)
            self.assertCountEqual([c.args[0] for c in factory.call_args_list], VARIANTS)

    def test_limits_and_isolation(self):
        self.call("/api/read", {}, 409)
        docs = self.call("/api/start")["documents"]
        first = self.cookie
        self.call("/api/read", {"id": "not-a-record"}, 404)
        self.call("/api/read", [], 400)
        self.call("/investigation/cases.py", status=404)
        for index, doc in enumerate(docs[:LIMIT]):
            result = self.call("/api/read", {"id": doc["id"]})
            self.assertEqual(result["remaining"], LIMIT - index - 1)
        self.call("/api/read", {"id": docs[LIMIT]["id"]}, 409)
        self.assertEqual(self.call("/api/read", {"id": docs[0]["id"]})["remaining"], 0)
        self.cookie = ""
        self.call("/api/start")
        self.assertNotEqual(self.cookie, first)
        truth = self.server.sessions[self.cookie.split("=")[1]]["case"]["truth"]
        guessed = {k: truth[k] for k in ("verdict", "supplier", "amount", "evidence")}
        self.assertFalse(self.call("/api/submit", guessed)["passed"])
