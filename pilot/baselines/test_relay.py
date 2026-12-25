"""Inert local bytes only. No agents, services, or real corpus."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .audit import seal_after_close
from .preflight import EVIDENCE, WRAPPER, prepare, verify_start
from .relay import INDEX, WRITE, Relay, digest, encode, packed


class TestRelay(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.relay.require_current", return_value=None))
        self.enterContext(patch("pilot.baselines.preflight.require_current", return_value=None))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.dir = root / "host"
        self.t = SimpleNamespace(app=root/"app", state=root/"state", receipts=root/"proxy")
        self.t.app.mkdir()
        self.records = {f"D{i:02}": f"£{i}" for i in range(1, 14)}
        self.index = packed({"documents": [dict(id=k, title=k, source="s") for k in self.records]})
        self.inst = b"Research simulation.\n"
        prompt = self.inst + b"\n" + WRAPPER.encode()
        (self.t.app/"index.json").write_bytes(self.index)
        (self.t.app/"read.py").write_bytes(b"reader")
        self.pins = {k: digest(k.encode()) for k in EVIDENCE}
        self.pins.update({"linked": digest(json.dumps(self.records, sort_keys=True).encode()), "read.py": digest(b"reader"), "index.json": digest(self.index),
                          "instruction": digest(self.inst), "prompt": digest(prompt)})
        self.pin = digest(packed(self.pins))
        self.state = dict(seen=[], actions=[], order=[])
        self.t.state.write_bytes(packed(self.state))
        self.t.receipts.touch()
        self.history = []

    def start(self):
        prompt = prepare(self.t, self.inst, self.pins, self.pin, self.dir)
        self.text = prompt.decode()
        self.r = Relay(self.dir, prompt, self.index, self.request, self.display, self.search,
                       records=self.records, approved_sha256=self.pin)

    def request(self, key):
        order = self.state["order"]
        repeat = key in order
        if key not in self.records:
            status, obj = 404, dict(error="Unknown document")
        elif len(order) == 12 and not repeat:
            status, obj = 409, dict(error="12 distinct reads exhausted")
        else:
            if not repeat:
                order.append(key)
            status, obj = 200, dict(body=self.records[key], remaining=12-len(order))
        raw = json.dumps(obj).encode()
        self.state["seen"] = sorted(order)
        a = dict(id=key, status=status, remaining=12-len(order), repeat=repeat,
                 response_sha256=digest(raw))
        self.state["actions"].append(a)
        self.t.state.write_bytes(packed(self.state))
        with self.t.receipts.open("ab") as stream:
            stream.write(packed(dict(a, ordinal=len(self.state["actions"]), response_b64=encode(raw))))
        return status, raw

    @staticmethod
    def display(status, raw):
        obj = json.loads(raw)
        if status == 200:
            return 0, json.dumps(obj, ensure_ascii=False).encode()+b"\n", b""
        return 1, b"", obj["error"].encode()+b"\n"

    def send(self, cmd):
        self.history.extend([dict(role="user", text=self.text), dict(role="assistant", text=cmd)])
        (self.dir/f"turn-{len(self.history)//2}.json").write_bytes(packed(self.history[-2:]))
        self.text = self.r.advance(self.text, cmd, self.history)

    def seal(self, costs=None):
        (self.dir/"observer.json").write_bytes(packed({"complete": True}))
        (self.dir/"history.json").write_bytes(packed(self.history))
        return seal_after_close(self.t, self.dir, self.records, stopped=True, release_digest=None, approved_sha256=self.pin, costs=costs)

    def test_complete(self):
        self.start()
        self.send(INDEX)
        self.assertEqual(self.text.encode(), self.index)
        for i in [99, *range(1, 14), 2]:
            self.send(f"python /app/read.py D{i:02}")
        self.assertIn("£2", self.text)
        self.send(WRITE + " Report\r\n\n")
        with self.assertRaises(RuntimeError):
            self.r.advance("", INDEX, [])
        result = self.seal()
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["counts"], dict(requests=15, distinct=12, repeats=1, errors=2,
                                                service_successes=13, observed_responses=15))
        self.assertIsNone(result["costs"])
        self.assertEqual((self.dir/"report.md").read_bytes(), b" Report\r\n\n")
        with self.assertRaises(FileExistsError):
            self.seal()

    def test_nonpristine(self):
        self.t.receipts.write_bytes(b" ")
        with self.assertRaises(ValueError):
            self.start()

    def test_extra_file(self):
        (self.t.app/"extra").touch()
        with self.assertRaises(ValueError):
            self.start()

    def test_preflight(self):
        self.pin = "0"*64
        with self.assertRaises(ValueError):
            self.start()

    def test_no_reuse(self):
        self.start()
        with self.assertRaises(FileExistsError):
            self.start()

    def test_failed_batch(self):
        self.start()
        with self.assertRaises(ValueError):
            self.send("python /app/read.py D01\npython /app/read.py D02")
        self.assertFalse(self.state["actions"])
        self.assertTrue(self.seal()["gaps"])

    def test_transport(self):
        self.start()
        self.r.request = lambda key: (200, self.request(key)[1][:-2])
        with self.assertRaises(ValueError):
            self.send("python /app/read.py D01")
        result = self.seal()
        self.assertEqual(result["counts"]["distinct"], 1)
        self.assertIsNone(result["counts"]["observed_responses"])
        self.assertIn("state.json", result["sha256"])

    def test_gap_before_dispatch(self):
        self.start()
        with self.assertRaises(ValueError):
            self.r.advance(self.text, "python /app/read.py D01", [])
        self.assertFalse(self.state["actions"])

    def complete_one(self):
        self.start()
        self.send("python /app/read.py D01")
        self.send(WRITE+"end")

    def test_history_loss(self):
        self.complete_one()
        self.history[2]["text"] = ""
        self.assertTrue(self.seal()["gaps"])

    def test_proxy_duplicate(self):
        self.complete_one()
        self.t.receipts.write_bytes(self.t.receipts.read_bytes()*2)
        self.assertTrue(self.seal()["gaps"])

    def test_report_drift(self):
        self.complete_one()
        (self.dir/"report.md").write_bytes(b"changed")
        self.assertTrue(self.seal()["gaps"])

    def test_exposure_drift(self):
        self.complete_one()
        (self.t.app/"read.py").write_bytes(b"changed")
        self.assertIn("exposure drift", self.seal()["gaps"])

    def test_host_ack(self):
        thread = dict(cwd="/tmp/a", modelProvider="p", ephemeral=True, environments=[],
                      turns=[], preview="", projectId=None)
        ack = dict(thread=thread, isolatedDynamicTools=True, instructionSources=[],
                   runtimeWorkspaceRoots=[], approvalPolicy="never", model="m", modelProvider="p",
                   cwd="/tmp/a", serviceTier=None, sandbox=dict(type="readOnly", networkAccess=False))
        opts = dict(neutral_cwd="/tmp/a", model="m", provider="p")
        verify_start(ack, **opts)
        for field, value in [("isolatedDynamicTools", False), ("instructionSources", ["file"]),
                             ("thread", dict(thread, projectId="x"))]:
            with self.assertRaises(ValueError):
                verify_start({**ack, field: value}, **opts)

    def test_observer(self):
        from .observe import Observer
        self.start()
        obs = Observer("t", self.dir)
        def event(kind, **fields):
            return dict(threadId="t", turnId="1", item=dict(type=kind, **fields))
        events = [event("userMessage", content=[dict(type="text", text=self.text)]),
                  event("reasoning", text="ignored"),
                  event("agentMessage", text=WRITE+"end")]
        history = obs.record("1", events, "completed")
        self.r.advance(self.text, WRITE+"end", history)
        self.assertNotIn(b"ignored", (self.dir/"turn-1.json").read_bytes())
        with self.assertRaises(ValueError):
            obs.record("1", events, "completed")
        with self.assertRaises(ValueError):
            Observer("t", self.dir).record("1", [event("commandExecution")], "completed")

    @staticmethod
    def search(index, query):
        rows = [dict(id=r["id"], title=r["title"], source=r["source"])
                for r in json.loads(index)["documents"]
                if any(query.casefold() in value.casefold() for value in r.values())]
        return json.dumps(dict(documents=rows), ensure_ascii=False).encode()+b"\n"

    def test_free_search(self):
        self.start()
        for q in ("d01", "£1", "   ", "a b", "$(cat /etc/passwd)", ""):
            self.send("python /app/read.py --search "+q)
            if q:
                self.assertEqual(len(json.loads(self.text)["documents"]), int(q == "d01"))
            else:
                self.assertTrue(self.text.startswith("Usage: "))
        self.send(WRITE+"end")
        self.assertFalse(self.state["actions"])
        self.assertEqual(self.seal()["gaps"], [])

    def test_partial(self):
        from http.client import IncompleteRead
        self.start()
        def fail(key):
            exc = IncompleteRead(b"part")
            exc.status = 200
            raise exc
        self.r.request = fail
        with self.assertRaises(IncompleteRead):
            self.send("python /app/read.py D01")
        last = json.loads((self.dir/"relay.jsonl").read_bytes().splitlines()[-1])
        self.assertEqual(last, dict(event="transport_failure", status=200, partial_b64=encode(b"part")))

    def test_unapproved_display(self):
        self.start()
        self.r.display = lambda *args: (0, b"unapproved", b"")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            self.send("python /app/read.py D01")
        self.assertTrue(self.r.closed)

    def test_wrong_wire(self):
        for status, obj in [(200, dict(body="£1", remaining=9)), (200, dict(body="x", remaining=11)),
                            (404, dict(error="Unknown document"))]:
            with self.subTest(obj=obj):
                other = TestRelay()
                other.setUp()
                self.addCleanup(other.doCleanups)
                other.start()
                other.r.request = lambda key: (status, json.dumps(obj).encode())
                with self.assertRaisesRegex(ValueError, "unapproved"):
                    other.send("python /app/read.py D01")
                self.assertTrue(other.r.closed)

    def test_duplicates(self):
        from .relay import parse
        for raw in (b'{"seen":["D01"],"seen":[],"order":[],"actions":[]}',
                    b'{"a":{"status":404,"status":200}}', b'{"status":200,"status":404}'):
            with self.assertRaises(ValueError):
                parse(raw)
        self.t.state.write_bytes(b'{"seen":["D01"],"seen":[],"order":[],"actions":[]}')
        with self.assertRaises(ValueError):
            self.start()

    def test_interrupted(self):
        for raw in (None, b"[", b"["*2000 + b"]"*2000):
            other = TestRelay()
            other.setUp()
            self.addCleanup(other.doCleanups)
            other.complete_one()
            if raw is not None:
                (other.dir/"history.json").write_bytes(raw)
            (other.dir/"observer.json").write_bytes(packed({"complete": True}))
            (other.dir/"turn-3.json").symlink_to(other.t.state)
            seal = seal_after_close(other.t, other.dir, other.records,
                                    stopped=True, release_digest=None, approved_sha256=other.pin)
            self.assertTrue(seal["gaps"])
            for i in (1, 2):
                self.assertIn(f"turn-{i}.json", seal["sha256"])

    def test_observer_failure(self):
        from .observe import Observer
        self.complete_one()
        obs = Observer("t", self.dir)
        obs.history = self.history
        obs.turns.add("2")
        with self.assertRaises(ValueError):
            obs.record("2", [], "completed")
        obs.finish()
        result = seal_after_close(self.t, self.dir, self.records, stopped=True, release_digest=None, approved_sha256=self.pin)
        self.assertIn("incomplete observation", result["gaps"])

    def test_costs(self):
        for costs, valid in [({"cached_input_tokens": 2, "input_tokens": 1}, False),
                             ({"cached_input_tokens": 2, "input_tokens": 2}, True),
                             ({"output_tokens": 4}, True), (None, True)]:
            other = TestRelay()
            other.setUp()
            self.addCleanup(other.doCleanups)
            other.complete_one()
            result = other.seal(costs)
            self.assertEqual(not result["gaps"], valid)
            self.assertEqual(result["costs"], costs if valid else None)
