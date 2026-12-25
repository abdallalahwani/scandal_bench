import base64
import hashlib
import json
import unittest

from history import parse, reconcile


class HistoryTests(unittest.TestCase):
    def setUp(self):
        index = b'{"documents":[{"id":"D01","title":"A","source":"B"}]}'
        raw = b'{"error": "Unknown document"}'
        action = dict(id="D99", status=404, repeat=False, remaining=12,
                      response_sha256=hashlib.sha256(raw).hexdigest())
        receipt = dict(action, ordinal=1, response_b64=base64.b64encode(raw).decode())
        self.messages = [
            "prompt", "cat /app/index.json", index.decode(), "python /app/read.py --search hidden",
            '{"documents": []}\n', "python /app/read.py D99", "Unknown document\n",
            "write /app/report.md\nnote\n"]
        self.args = dict(prompt=b"prompt", index=index, report=b"note\n",
                         records={"D01": "hidden"},
                         state=json.dumps(dict(seen=[], order=[], actions=[action])).encode(),
                         receipts=json.dumps(receipt).encode() + b"\n",
                         clients=[("D99", 404, raw, 1, b"", b"Unknown document\n")])

    def run_check(self):
        history = json.dumps([dict(role=("user", "assistant")[i % 2], text=s)
                              for i, s in enumerate(self.messages)]).encode()
        return reconcile(history=history, history_sha256=hashlib.sha256(history).hexdigest(),
                         **self.args)

    def test_joint_truncation(self):
        self.assertEqual(self.run_check(), [])
        self.args.update(state=b'{"seen":[],"order":[],"actions":[]}', receipts=b"", clients=[])
        self.assertRaises(ValueError, self.run_check)

    def test_independent_visible_edits(self):
        for i in (0, 2, 4, 6, 7):
            self.messages[i] += " "
            self.assertRaises(ValueError, self.run_check)
            self.messages[i] = self.messages[i][:-1]

    def test_browse_rejects_duplicate_index(self):
        self.args.update(state=b'{"seen":[],"order":[],"actions":[]}', receipts=b"", clients=[])
        self.messages = ["prompt", "cat /app/index.json", self.args["index"].decode(),
                         self.messages[-1]]
        self.assertEqual(self.run_check(), [])
        self.args["index"] = b'{"documents":[],' + self.args["index"][1:]
        self.messages[2] = self.args["index"].decode()
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            self.run_check()

    def test_duplicate_keys(self):
        self.assertRaises(ValueError, parse, b'{"actions":[{"ordinal":999,"ordinal":1}]}')
        self.assertRaises(ValueError, parse, b'{"seen": [], "seen": []}')
