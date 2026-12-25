"""Recorded-shape offline stub. Never connect to a server or start a model."""
import unittest
from unittest.mock import patch

from . import test_relay
from .protocol import drive
from .audit import seal_after_close
from .relay import INDEX, WRITE, parse


class Stub:
    def __init__(self):
        self.calls = []
        self.commands = iter([INDEX, "python /app/read.py --search example",
                              "python /app/read.py D99", "python /app/read.py D01",
                              WRITE + "  unchanged\n"])
        self.account = "chatgpt"
        self.isolated = True

    def call(self, method, params):
        self.calls.append(method)
        if method == "account/read":
            return dict(requiresOpenaiAuth=True, account=dict(type=self.account, planType="test"))
        return dict(thread=dict(id="stub", cwd="/tmp/a", modelProvider="openai", ephemeral=True,
                                environments=[], turns=[], preview="", projectId=None),
                    isolatedDynamicTools=self.isolated, instructionSources=[], runtimeWorkspaceRoots=[],
                    approvalPolicy="never", model="test", modelProvider="openai", cwd="/tmp/a",
                    serviceTier=None, sandbox=dict(type="readOnly", networkAccess=False))

    def turn(self, params):
        assert set(params) == {"threadId", "input"}
        reply = next(self.commands)
        self.calls.append("turn")
        turn = str(len(self.calls))
        source = dict(threadId="stub", turnId=turn)
        return turn, [
            ("item/started", dict(source, item=dict(id="u", type="userMessage", content=params["input"]))),
            ("item/completed", dict(source, item=dict(id="u", type="userMessage", content=params["input"]))),
            ("item/started", dict(source, item=dict(id="out", type="agentMessage", text=""))),
            ("item/agentMessage/delta", dict(source, itemId="out", delta=reply)),
            ("item/completed", dict(source, item=dict(type="agentMessage", id="out", text=reply))),
            ("turn/completed", dict(threadId="stub", turn=dict(id=turn, status="completed")))]


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.protocol.require_current", return_value=None))
        self.f = test_relay.TestRelay()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.start()
        self.channel = Stub()
        self.auth = dict(approval="stub", assembly=self.f.pins["assembly"],
                         non_metered="stub", tool_inventory="stub")

    def drive(self):
        drive(self.channel, self.f.r, neutral_cwd="/tmp/a", model="test",
              plan="test", authorization=self.auth)

    def test_exact(self):
        self.drive()
        history = parse((self.f.dir/"history.json").read_bytes())
        self.assertEqual(history[6]["text"], "Unknown document\n")
        self.assertEqual((self.f.dir/"report.md").read_bytes(), b"  unchanged\n")
        result = seal_after_close(self.f.t, self.f.dir, self.f.records,
                                  stopped=True, release_digest=None, approved_sha256=self.f.pin)
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["counts"]["observed_responses"], 2)
        with self.assertRaises(ValueError):
            self.drive()

    def test_billing(self):
        del self.auth["non_metered"]
        with self.assertRaises(ValueError):
            self.drive()
        self.assertFalse(self.channel.calls)

    def test_api_key(self):
        self.channel.account = "apiKey"
        with self.assertRaises(ValueError):
            self.drive()
        self.assertEqual(self.channel.calls, ["account/read"])

    def test_tools(self):
        self.channel.isolated = False
        with self.assertRaises(ValueError):
            self.drive()
        self.assertNotIn("turn", self.channel.calls)

    def test_truncated_stream(self):
        turn = self.channel.turn
        def truncate(params):
            key, events = turn(params)
            events[3][1]["delta"] = "partial"
            return key, events
        self.channel.turn = truncate
        with self.assertRaises(ValueError):
            self.drive()
        self.assertEqual(parse((self.f.dir/"observer.json").read_bytes()), {"complete": False})

    def test_wrong_assembly(self):
        self.auth["assembly"] = "wrong"
        with self.assertRaises(ValueError):
            self.drive()
        self.assertFalse(self.channel.calls)

    def test_dirty_relay(self):
        self.f.send(INDEX)
        with self.assertRaises(ValueError):
            self.drive()
        self.assertFalse(self.channel.calls)

    def test_modified_prompt(self):
        self.f.r.first = "altered"
        with self.assertRaises(ValueError):
            self.drive()
        self.assertFalse(self.channel.calls)

    def test_closed_relay(self):
        self.f.r.closed = True
        with self.assertRaises(ValueError):
            self.drive()
        self.assertFalse(self.channel.calls)

    def test_spurious_events(self):
        for fault in ("orphan", "wrong", "null", "duplicate"):
            with self.subTest(fault=fault):
                f = test_relay.TestRelay()
                f.setUp()
                self.addCleanup(f.doCleanups)
                f.start()
                channel = Stub()
                original = channel.turn
                def corrupt(params):
                    key, events = original(params)
                    if fault == "orphan":
                        events.insert(1, events[0])
                    elif fault == "wrong":
                        events[0][1]["item"]["content"] = [{"type":"text", "text":"other"}]
                    elif fault == "null":
                        events.insert(-1, ("turn/completed", dict(threadId="stub", turn=dict(id=key,status=None))))
                    else:
                        events.append(events[-1])
                    return key, events
                channel.turn = corrupt
                with self.assertRaises(ValueError):
                    drive(channel, f.r, neutral_cwd="/tmp/a", model="test", plan="test", authorization=self.auth)
