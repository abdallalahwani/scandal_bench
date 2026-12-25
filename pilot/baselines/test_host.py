"""No process creation. Only inert callback and channel fixtures."""
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .audit import seal_after_close
from .host import handoff
from .relay import digest, packed
from .test_protocol import Stub
from . import test_relay


class HostTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("pilot.baselines.host.require_current", return_value=None))
        self.enterContext(patch("pilot.baselines.stdio.require_current", return_value=None))
        self.enterContext(patch("pilot.baselines.protocol.require_current", return_value=None))
        f = self.f = test_relay.TestRelay()
        f.setUp()
        self.addCleanup(f.doCleanups)
        cwd = f.dir.parent / "neutral"
        cwd.mkdir(mode=0o700)
        f.t.request = f.request
        f.t.errors = f.dir.parent/"errors"
        channel = self.channel = Stub()
        call = channel.call

        def response(method, params):
            result = call(method, params)
            if method == "thread/start":
                result["cwd"] = result["thread"]["cwd"] = str(cwd)
            return result
        channel.call = response
        release = dict(serviceTier=None, authorization=dict(assembly=f.pins["assembly"], approval="stub",
                                          non_metered="stub", tool_inventory="stub"),
                       evidence=f.pin, neutral_cwd=str(cwd), model="test", plan="test")
        self.kw = dict(release=release, release_digest=digest(packed(release)),
                       evidence=f.pins, instruction=f.inst, records=f.records,
                       reader=SimpleNamespace(search_output=f.search, display=f.display),
                       open_channel=lambda path, **kwargs: nullcontext(channel))

    def test_handoff(self):
        f = self.f
        handoff(f.t, f.dir, **self.kw)
        result = seal_after_close(f.t, f.dir, f.records, stopped=True, release_digest=self.kw["release_digest"], approved_sha256=f.pin)
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["counts"]["observed_responses"], 2)
        self.assertEqual((f.dir/"report.md").read_bytes(), b"  unchanged\n")

    def test_modified_approval(self):
        self.kw["release"]["plan"] = "other"
        with self.assertRaises(ValueError):
            handoff(self.f.t, self.f.dir, **self.kw)
        self.assertFalse(self.channel.calls)

    def test_host_omission(self):
        for missing in ("release.json", "channel.json", "startup.json", "ack.json",
                        "reservation.json", "sent-1.txt", "all", "false_ack"):
            with self.subTest(missing=missing):
                other = HostTests()
                other.setUp()
                self.addCleanup(other.doCleanups)
                f = other.f
                handoff(f.t, f.dir, **other.kw)
                if missing == "false_ack":
                    (f.dir/"ack.json").write_bytes(packed(dict(isolatedDynamicTools=False)))
                elif missing == "all":
                    for path in [f.dir/"reservation.json", *f.dir.glob("sent-*.txt")]:
                        path.unlink()
                else:
                    (f.dir/missing).unlink()
                result = seal_after_close(f.t, f.dir, f.records, stopped=True,
                                          release_digest=other.kw["release_digest"],
                                          approved_sha256=f.pin)
                self.assertTrue(result["gaps"])
                self.assertIsNone(result["counts"]["observed_responses"])

    def test_binary_bridge(self):
        from contextlib import contextmanager
        from io import BytesIO
        from .host import bridge_callback
        from .stdio import StdioChannel
        from .test_stdio import recording, wire
        from .relay import INDEX, WRITE
        f = self.f

        @contextmanager
        def scripted(cwd, **kwargs):
            frames = []
            text = (f.dir/"prompt.txt").read_text()
            commands = [INDEX, "python /app/read.py --search xyz", "python /app/read.py D99",
                        "python /app/read.py D01", "python /app/read.py D01", WRITE+"  £\r\n"]
            for n, reply in enumerate(commands):
                events = recording(text, str(n), 4+n)
                events[2]["result"]["cwd"] = str(cwd)
                events[2]["result"]["thread"]["cwd"] = str(cwd)
                events[3]["params"]["thread"]["cwd"] = str(cwd)
                events[9]["params"]["delta"] = reply
                events[10]["params"]["delta"] = ""
                events[11]["params"]["item"]["text"] = reply
                frames.extend(events[4:] if n else events)
                if n == 0:
                    text = f.index.decode()
                elif n == 1:
                    text = '{"documents": []}\n'
                elif n == 2:
                    text = "Unknown document\n"
                else:
                    text = '{"body": "£1", "remaining": 11}\n'
            channel = StdioChannel(BytesIO(wire(frames)), BytesIO())
            yield channel
            channel.finish()

        self.kw["release"].update(model="stub", plan="plus")
        self.kw["release_digest"] = digest(packed(self.kw["release"]))
        self.kw["open_channel"] = scripted
        submit = bridge_callback(f.dir, **self.kw)
        self.assertEqual(submit(f.t, f.inst), "  £\r\n".encode())
        with self.assertRaises(RuntimeError):
            submit(f.t, f.inst)
        result = seal_after_close(f.t, f.dir, f.records, stopped=True,
                                  release_digest=self.kw["release_digest"], approved_sha256=f.pin)
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["counts"]["observed_responses"], 3)

    def test_worker_thread_no_process(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import MagicMock, patch
        from .host import local_stdio
        executable = self.f.t.app/"read.py"
        process = MagicMock(returncode=0)
        process.__enter__.return_value = process
        adapter = MagicMock()
        def invoke():
            with local_stdio(self.f.t.app, executable=executable,
                             binary_sha256=digest(executable.read_bytes()), home=self.f.t.app,
                             adapter=adapter):
                pass
        with patch("pilot.baselines.host.subprocess.Popen", return_value=process) as spawn:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(invoke).result()
        self.assertEqual(set(spawn.call_args.kwargs["env"]), {"HOME", "PATH"})
        self.assertIn("chatgpt", spawn.call_args.args[0])
        adapter.return_value.finish.assert_called_once()
        process.kill.assert_not_called()

    def test_cost_reconciliation(self):
        for host, conflict in (({"input_tokens": 1}, True), ({"input_tokens": 7}, False),
                               ({"elapsed_ms": 3}, False), (None, False)):
            other = HostTests()
            other.setUp()
            self.addCleanup(other.doCleanups)
            f = other.f
            other.channel.usage = [dict(total=dict(inputTokens=7, cachedInputTokens=1, outputTokens=3))]
            handoff(f.t, f.dir, **other.kw)
            result = seal_after_close(f.t, f.dir, f.records, stopped=True, costs=host,
                                      release_digest=other.kw["release_digest"], approved_sha256=f.pin)
            self.assertEqual(result["counter_sources"]["channel"]["input_tokens"], 7)
            self.assertEqual(result["counter_sources"]["host"], host)
            self.assertEqual(bool(result["gaps"]), conflict)
            if conflict:
                self.assertIsNone(result["costs"])
            else:
                self.assertEqual(result["costs"]["output_tokens"], 3)

    def test_cancellation(self):
        from threading import Event
        self.f.t.cancelled = Event()
        self.f.t.cancelled.set()
        self.kw["open_channel"] = lambda *a, **kw: self.fail("factory entered")
        with self.assertRaises(RuntimeError):
            handoff(self.f.t, self.f.dir, **self.kw)
        self.assertFalse(self.channel.calls)

    def test_harbor_transfer(self):
        from .audit import seal_harbor
        from .host import bridge_callback
        for drift in (False, True):
            other = HostTests()
            other.setUp()
            self.addCleanup(other.doCleanups)
            f = other.f
            logs, transfer = f.dir.parent/"logs", f.dir.parent/"transfer"
            logs.mkdir()
            transfer.mkdir()
            submitted = bridge_callback(f.dir, **other.kw)(f.t, f.inst)
            (f.t.app/"Dockerfile").write_bytes(b"build-only")
            (transfer/"submission.md").write_bytes(submitted)
            (logs/"report.md").write_bytes(b"changed" if drift else submitted)
            (logs/"state.json").write_bytes(f.t.state.read_bytes())
            (logs/"receipts.jsonl").write_bytes(f.t.receipts.read_bytes())
            result = seal_harbor(f.dir, f.records, public=f.t.app, transfer=transfer, logs=logs,
                                 approved_sha256=f.pin, release_digest=other.kw["release_digest"],
                                 stopped=True)
            self.assertEqual(bool(result["gaps"]), drift)

    def test_cancel_at_close_or_return(self):
        from contextlib import contextmanager
        from threading import Event
        from unittest.mock import patch
        from .host import bridge_callback, read_bytes
        for stage in ("close", "return"):
            other = HostTests()
            other.setUp()
            self.addCleanup(other.doCleanups)
            f = other.f
            f.t.cancelled = Event()

            @contextmanager
            def factory(cwd, cancelled):
                yield other.channel
                if stage == "close":
                    cancelled.set()

            def read(path):
                data = read_bytes(path)
                if stage == "return" and path.name == "report.md":
                    f.t.cancelled.set()
                return data

            other.kw["open_channel"] = factory
            submit = bridge_callback(f.dir, **other.kw)
            with patch("pilot.baselines.host.read_bytes", read), self.assertRaises(RuntimeError):
                submit(f.t, f.inst)
            result = seal_after_close(f.t, f.dir, f.records, stopped=True,
                                      release_digest=other.kw["release_digest"], approved_sha256=f.pin)
            self.assertIn("cancelled handoff", result["gaps"])
            self.assertIsNone(result["counts"]["observed_responses"])

    def test_blocked_deadline(self):
        from functools import partial
        from threading import Event
        from unittest.mock import MagicMock, patch
        from .host import local_stdio
        executable = self.f.t.app/"read.py"
        process = MagicMock(returncode=-9)
        process.__enter__.return_value = process
        killed = Event()
        process.kill.side_effect = killed.set

        def block(params):
            self.assertTrue(killed.wait(2))
            raise EOFError()

        self.channel.turn = MagicMock(side_effect=block)
        self.kw["open_channel"] = partial(local_stdio, executable=executable,
            binary_sha256=digest(executable.read_bytes()), home=self.f.t.app,
            adapter=lambda *streams: self.channel)
        with patch("pilot.baselines.host.subprocess.Popen", return_value=process), \
                patch("pilot.baselines.host._TIMEOUT", 0.02), self.assertRaises(TimeoutError):
            handoff(self.f.t, self.f.dir, **self.kw)
        process.kill.assert_called_once()
        self.channel.turn.assert_called_once()
        result = seal_after_close(self.f.t, self.f.dir, self.f.records, stopped=True,
                                  release_digest=self.kw["release_digest"], approved_sha256=self.f.pin)
        self.assertIn("channel closure unconfirmed", result["gaps"])
        self.assertFalse(self.f.state["actions"])

    def test_buffered_after_deadline(self):
        from functools import partial
        from threading import Event
        from unittest.mock import MagicMock, patch
        from .host import local_stdio
        from .relay import WRITE
        for reply in ("python /app/read.py D01", WRITE+"late"):
            other = HostTests()
            other.setUp()
            self.addCleanup(other.doCleanups)
            f = other.f
            executable = f.t.app/"read.py"
            process = MagicMock(returncode=-9)
            process.__enter__.return_value = process
            killed = Event()
            process.kill.side_effect = killed.set
            original = other.channel.turn
            other.channel.commands = iter([reply])

            def buffered(params):
                ready = original(params)
                self.assertTrue(killed.wait(2))
                return ready

            other.channel.turn = MagicMock(side_effect=buffered)
            other.kw["open_channel"] = partial(local_stdio, executable=executable,
                binary_sha256=digest(executable.read_bytes()), home=f.t.app,
                adapter=lambda *streams: other.channel)
            with patch("pilot.baselines.host.subprocess.Popen", return_value=process), \
                    patch("pilot.baselines.host._TIMEOUT", 0.05), self.assertRaises(TimeoutError):
                handoff(f.t, f.dir, **other.kw)
            other.channel.turn.assert_called_once()
            self.assertFalse(f.state["actions"])
            self.assertFalse((f.dir/"report.md").exists())
            result = seal_after_close(f.t, f.dir, f.records, stopped=True,
                                      release_digest=other.kw["release_digest"], approved_sha256=f.pin)
            self.assertIn("channel closure unconfirmed", result["gaps"])
            self.assertIsNone(result["counts"]["observed_responses"])
