"""Inert binary recordings only. No connection, launcher or account access."""

from io import BytesIO
import json
import unittest
from unittest.mock import patch

from . import test_relay
from .preflight import isolation_options
from .protocol import drive
from .relay import WRITE
from .stdio import StdioChannel

OPTIONS = dict(isolation_options(), cwd="/tmp/a", model="stub", modelProvider="openai")
ACCOUNT = {"refreshToken": False}
OUTPUT = WRITE + "  unchanged £\n"


def inputs(text):
    return dict(threadId="t", input=[dict(type="text", text=text)])


def recording(text="example", key="a", seq=4):
    thread = dict(id="t", sessionId="s", cliVersion="0", createdAt=1, updatedAt=1, cwd="/tmp/a",
                  status=dict(type="idle"), source="appServer", ephemeral=True, projectId=None,
                  preview="", turns=[], environments=[], modelProvider="openai")
    ack = dict(thread=thread, approvalPolicy="never", approvalsReviewer="user", cwd="/tmp/a",
               model="stub", modelProvider="openai", serviceTier=None, sandbox=dict(type="readOnly", networkAccess=False),
               instructionSources=[], runtimeWorkspaceRoots=[], isolatedDynamicTools=True)
    turn = dict(id=key, status="inProgress", items=[])
    source = dict(threadId="t", turnId=key)
    user = dict(id="u", type="userMessage", content=inputs(text)["input"])
    reply = dict(id="m", type="agentMessage", text="")
    counts = dict(cachedInputTokens=0, inputTokens=1, outputTokens=2, reasoningOutputTokens=0, totalTokens=3)

    def event(method, **params):
        return dict(method=method, params=params)

    return [
        dict(id=1, result=dict(codexHome="/stub", platformFamily="unix", platformOs="macos", userAgent="stub")),
        dict(id=2, result=dict(requiresOpenaiAuth=True, account=dict(type="chatgpt", planType="plus", email=""))),
        dict(id=3, result=ack),
        event("thread/started", thread=thread.copy()),
        dict(id=seq, result=dict(turn=turn)),
        event("turn/started", threadId="t", turn=turn.copy()),
        event("item/started", **source, item=user, startedAtMs=1),
        event("item/completed", **source, item=user.copy(), completedAtMs=2),
        event("item/started", **source, item=reply, startedAtMs=3),
        event("item/agentMessage/delta", **source, itemId="m", delta=WRITE),
        event("item/agentMessage/delta", **source, itemId="m", delta=OUTPUT[len(WRITE):]),
        event("item/completed", **source, item=dict(reply, text=OUTPUT, phase="final_answer"), completedAtMs=4),
        event("thread/tokenUsage/updated", **source, tokenUsage=dict(last=counts, total=counts)),
        event("turn/completed", threadId="t", turn=dict(turn, status="completed", itemsView="notLoaded")),
    ]


def wire(frames):
    return b"".join(json.dumps(f).encode() + b"\n" for f in frames)


def start(channel):
    channel.call("account/read", ACCOUNT)
    channel.call("thread/start", OPTIONS)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.stdio.require_current", return_value=None))
        self.enterContext(patch("pilot.baselines.protocol.require_current", return_value=None))

    def channel(self, data):
        self.output = BytesIO()
        self.ch = StdioChannel(BytesIO(data), self.output)
        return self.ch

    def test_drive(self):
        fixture = test_relay.TestRelay()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.start()
        ch = self.channel(wire(recording(fixture.text)))
        drive(ch, fixture.r, neutral_cwd="/tmp/a", model="stub", plan="plus",
              authorization=dict(approval="stub", assembly=fixture.pins["assembly"],
                                 non_metered="stub", tool_inventory="stub"))
        ch.finish()
        self.assertEqual((fixture.dir / "report.md").read_bytes(), "  unchanged £\n".encode())
        sent = list(map(json.loads, self.output.getvalue().splitlines()))
        self.assertEqual([x["method"] for x in sent],
                         ["initialize", "initialized", "account/read", "thread/start", "turn/start"])
        self.assertEqual([x.get("id") for x in sent], [1, None, 2, 3, 4])
        self.assertEqual([x["params"] for x in sent[2:]], [ACCOUNT, OPTIONS, inputs(fixture.text)])
        self.assertEqual(ch.usage, [recording()[-2]["params"]["tokenUsage"]])

    def test_order_and_two_turns(self):
        frames = recording()
        for i in (2, 4):
            frames[i:i+2] = reversed(frames[i:i+2])
        ch = self.channel(wire(frames + recording("next", "b", 5)[4:]))
        start(ch)
        key, events = ch.turn(inputs("example"))
        self.assertEqual(key, "a")
        self.assertEqual(events, [(x["method"], x["params"]) for x in frames[6:]
                                  if x["method"] != "thread/tokenUsage/updated"])
        self.assertEqual(ch.turn(inputs("next"))[0], "b")
        ch.finish()

    def reject(self, data):
        ch = self.channel(data)
        with self.assertRaises(ValueError):
            start(ch)
            ch.turn(inputs("example"))
            ch.finish()
        before = self.output.getvalue()
        with self.assertRaises(ValueError):
            ch.call("account/read", ACCOUNT)
        self.assertEqual(before, self.output.getvalue())

    def test_every_required_frame(self):
        for i in range(len(recording())):
            if i == 12:  # counters are optional
                continue
            with self.subTest(index=i):
                frames = recording()
                del frames[i]
                self.reject(wire(frames))

    def test_request_at_each_boundary(self):
        for i in range(len(recording())+1):
            with self.subTest(index=i):
                frames = recording()
                frames.insert(i, dict(id=1, method="item/tool/call", params={}))
                self.reject(wire(frames))

    def test_corruption(self):
        duplicate = wire(recording()).replace(b'"id": 1', b'"id":2,"id":1', 1)
        for raw in (duplicate, b"\xff\n", b"\n", wire(recording())[:-1],
                    b'{"id":1,"result":NaN}\n', b'{"id":1,"error":{}}\n'):
            self.reject(raw)
        for path, value in [
                ((0, "id"), True), ((1, "id"), 1), ((1, "result", "account", "type"), "apiKey"),
                ((2, "result", "sandbox", "networkAccess"), True),
                ((2, "result", "thread", "dynamicTools"), []),
                ((3, "params", "thread", "id"), "other"), ((5, "params", "turn", "id"), "old"),
                ((6, "params", "item", "type"), "hookPrompt"), ((7, "params", "threadId"), "other"),
                ((8, "params", "item", "type"), "commandExecution"), ((9, "params", "turnId"), "old"),
                ((9, "params", "itemId"), "old"), ((10, "method"), "unrelated"),
                ((11, "params", "item", "text"), "changed"), ((11, "params", "item", "memoryCitation"), {}),
                ((12, "params", "turnId"), "old"), ((13, "params", "turn", "status"), "failed"),
                ((13, "params", "turn", "items"), [dict(type="webSearch")])]:
            with self.subTest(path=path):
                frames = recording()
                node = frames
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                self.reject(wire(frames))

    def test_reasoning_and_missing_usage(self):
        frames = recording()
        del frames[12]
        for index in (6, 7):
            event = dict(frames[index]["params"], item=dict(type="reasoning", id="r", summary=[]))
            frames.insert(index + 2, dict(method=frames[index]["method"], params=event))
        ch = self.channel(wire(frames))
        start(ch)
        _, events = ch.turn(inputs("example"))
        self.assertEqual(events[3][1], frames[9]["params"])
        self.assertEqual(ch.usage, [])
        ch.finish()

    def test_short_write_is_terminal(self):
        class Short(BytesIO):
            def write(self, data):
                return super().write(data[:1])
        output = Short()
        ch = StdioChannel(BytesIO(wire(recording())), output)
        for _ in range(2):
            with self.assertRaises(ValueError):
                ch.call("account/read", ACCOUNT)
        self.assertEqual(output.getvalue(), b"{")

    def test_replay_and_overrides(self):
        ch = self.channel(wire(recording() + recording(seq=5)[4:]))
        start(ch)
        ch.turn(inputs("example"))
        with self.assertRaises(ValueError):
            ch.turn(inputs("example"))
        for method, params in [("account/read", dict(refreshToken=True)), ("thread/resume", {})]:
            ch = self.channel(b"")
            with self.assertRaises(ValueError):
                ch.call(method, params)
            self.assertFalse(self.output.getvalue())
        ch = self.channel(wire(recording()))
        start(ch)
        before = self.output.getvalue()
        with self.assertRaises(ValueError):
            ch.turn(dict(inputs("example"), tools=[]))
        self.assertEqual(self.output.getvalue(), before)


class EvidenceChecks(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.stdio.require_current", return_value=None))
        self.enterContext(patch("pilot.baselines.protocol.require_current", return_value=None))

    def test_tier(self):
        for tier in ("priority", "missing", None):
            frames = recording()
            ack = frames[2]["result"]
            if tier == "missing":
                del ack["serviceTier"]
            else:
                ack["serviceTier"] = tier
            channel = StdioChannel(BytesIO(wire(frames)), BytesIO())
            if tier is None:
                start(channel)
            else:
                with self.assertRaises(ValueError):
                    start(channel)

    def test_complete_snapshot(self):
        for view, exact in (("full", True), ("full", False), (None, True), (None, False)):
            frames = recording()
            turn = frames[-1]["params"]["turn"]
            if view is None:
                del turn["itemsView"]
            else:
                turn["itemsView"] = view
            if exact:
                turn["items"] = [x["params"]["item"] for x in frames
                                 if x.get("method") == "item/completed"]
            channel = StdioChannel(BytesIO(wire(frames)), BytesIO())
            start(channel)
            if exact:
                channel.turn(inputs("example"))
                channel.finish()
            else:
                with self.assertRaises(ValueError):
                    channel.turn(inputs("example"))
