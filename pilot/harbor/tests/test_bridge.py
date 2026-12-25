"""Exercise the host boundary without starting an actor or a container."""
import base64
import asyncio
import tempfile
from pathlib import Path
import hashlib
import json
import shlex
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from pilot.harbor import bridge
except ModuleNotFoundError as exc:
    if exc.name != "harbor":
        raise
    bridge = None


@unittest.skipIf(bridge is None, "Use the local Harbor interpreter")
class Bridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Scope historical mechanics to this test's opaque fixtures.
        self.enterContext(patch("pilot.harbor.authority.deny_unbound"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.evidence = Path(tmp.name) / "private"
        self.report = bytearray()
        self.published = False
        self.received = []
        self.complete = True
        self.agent = bridge.RelayAgent.__new__(bridge.RelayAgent)
        self.agent.model_name = None
        self.agent.mcp_servers = []
        reset = patch.multiple(bridge, _bound=False, _callback=None)
        reset.start()
        self.addCleanup(reset.stop)

    async def exec(self, command, user, timeout_sec):
        exe, isolated, no_cache, flag, script, *args = shlex.split(command)
        self.assertEqual([exe, isolated, no_cache, flag], ["python", "-I", "-B", "-c"])
        self.assertEqual(user, "root" if script == bridge._INITIAL else "investigator")
        stdout = ""
        if script in (bridge._PUBLIC, bridge._INITIAL):
            data = ({"index.json": b"{}", "read.py": b"# test"} if script == bridge._PUBLIC
                    else {"state.json": b'{"seen":[],"order":[],"actions":[]}', "receipts.jsonl": b""})
            stdout = json.dumps({k: base64.b64encode(v).decode() for k, v in data.items()})
        elif script == bridge._REQUEST:
            self.received.append(args)
            stdout = json.dumps([self.complete, 200, "YWJj"])
        elif script == bridge._REPORT:
            self.assertEqual(args[0], "ab" if self.report else "xb")
            self.report.extend(base64.b64decode(args[1], validate=True))
        elif script == bridge._HASH:
            stdout = hashlib.sha256(self.report).hexdigest()
            self.assertEqual(args, [stdout])
            self.published = True
        else:
            self.fail("Unexpected script")
        return SimpleNamespace(return_code=0, stdout=stdout, stderr="")

    async def test_single_use(self):
        note = b"$(literal)\n" * 5000
        def callback(t, instruction):
            self.assertEqual(instruction, b"example\n")
            self.assertFalse(t.errors.exists())
            self.late = t.request
            self.assertEqual(t.request("D01"), (200, b"abc"))
            return note

        bridge.bind(callback, evidence_dir=self.evidence)
        await self.agent.setup(self)
        await self.agent.run("example\n", self, None)
        self.assertEqual(self.report, note)
        self.assertTrue(self.published)
        with self.assertRaises(RuntimeError):
            self.late("D02")
        self.assertEqual(self.received, [["D01"]])
        with self.assertRaises(RuntimeError):
            bridge.bind(callback, evidence_dir=self.evidence)
        with self.assertRaises(RuntimeError):
            await self.agent.run("", self, None)

    async def test_interrupted(self):
        self.complete = False
        bridge.bind(lambda t, _: t.request("D99"), evidence_dir=self.evidence)
        with self.assertRaisesRegex(RuntimeError, "Incomplete") as failure:
            await self.agent.run("", self, None)
        self.assertEqual(failure.exception.partial, b"abc")
        self.assertEqual(failure.exception.status, 200)
        self.assertEqual(self.received, [["D99"]])
        self.assertFalse(self.report)

    async def test_invalid_id(self):
        bridge.bind(lambda t, _: t.request("D01;false"), evidence_dir=self.evidence)
        with self.assertRaises(ValueError):
            await self.agent.run("", self, None)
        self.assertFalse(self.received)

    async def test_cancel_drains(self):
        await self._cancel_drains(1)

    async def test_repeated_cancel_drains(self):
        await self._cancel_drains(2)

    async def _cancel_drains(self, count):
        entered, finish = asyncio.Event(), asyncio.Event()
        execute = self.exec

        async def delay(**kw):
            if bridge._REQUEST == shlex.split(kw["command"])[4]:
                entered.set()
                await finish.wait()
            return await execute(**kw)

        def callback(t, _):
            self.temp_app = t.app
            self.assertEqual(t.request("D01"), (200, b"abc"))
            self.assertTrue(t.cancelled.is_set())
            with self.assertRaises(RuntimeError):
                t.request("D02")
            self.drained = True
            return b"cancelled"

        bridge.bind(callback, evidence_dir=self.evidence)
        task = asyncio.create_task(self.agent.run("", SimpleNamespace(exec=delay), None))
        await asyncio.wait_for(entered.wait(), 3)
        for _ in range(count):
            task.cancel()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            self.assertTrue(self.temp_app.exists())
        finish.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.drained)
        self.assertFalse(self.temp_app.exists())
        self.assertEqual(self.received, [["D01"]])
        self.assertFalse(self.published)

    async def test_interrupted_transfer(self):
        note = b"x" * 30000
        execute = self.exec

        async def fail(**kw):
            if self.report:
                raise RuntimeError("transfer stopped")
            return await execute(**kw)

        bridge.bind(lambda t, _: note, evidence_dir=self.evidence)
        with self.assertRaisesRegex(RuntimeError, "transfer stopped"):
            await self.agent.run("", SimpleNamespace(exec=fail), None)
        self.assertFalse(self.published)
        self.assertEqual((self.evidence / "submission.md").read_bytes(), note)
        self.assertTrue((self.evidence / "failure.txt").exists())
