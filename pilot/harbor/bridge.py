"""Host-only Harbor adapter. No default transport, actor or credentials."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import re
import shlex
import tempfile
import threading
from types import SimpleNamespace

from harbor.agents.base import BaseAgent

from . import authority

_callback = None
_bound = False


def bind(callback, *, evidence_dir=None):
    """Install one authorized synchronous host callback for a single Harbor run."""
    global _callback, _bound
    authority.deny_unbound("bridge")
    if _bound or not callable(callback):
        raise RuntimeError("Expected a single host binding")
    if evidence_dir is None:
        evidence_dir = Path(tempfile.mkdtemp(prefix="transfer-", dir="/tmp"))
    else:
        evidence_dir = Path(evidence_dir)
        evidence_dir.mkdir(mode=0o700)
    _callback, _bound = (callback, evidence_dir), True
    return evidence_dir


_PUBLIC = """
import os, base64, json, pathlib, pwd
root = pathlib.Path('/app')
assert pwd.getpwuid(os.geteuid()).pw_name == 'investigator'
assert sorted(p.name for p in root.iterdir()) == ['index.json', 'read.py']
assert all(not os.access('/run/archive/' + p, os.R_OK) for p in ('state.json','receipts.jsonl','seal.sock'))
assert not os.path.exists('/tests/check.py')
assert all(row.split()[1] != '00000000' for row in open('/proc/net/route').readlines()[1:])
assert all(not p.is_symlink() and p.stat().st_uid == 0 and not os.access(p, os.W_OK) for p in root.iterdir())
print(json.dumps({p.name:base64.b64encode(p.read_bytes()).decode() for p in root.iterdir()}))
"""
_INITIAL = """
import base64,json,os,pathlib
root=pathlib.Path('/run/archive')
assert os.geteuid()==0 and os.statvfs(root).f_flag & os.ST_RDONLY
assert not (root/'errors.jsonl').exists() and (root/'seal.sock').is_socket()
print(json.dumps({k:base64.b64encode((root/k).read_bytes()).decode() for k in ['state.json','receipts.jsonl']}))
"""
_REQUEST = """
import base64,sys,json,http.client
sys.path.insert(0,'/app')
import read
try:
    status,raw=read.request(sys.argv[1])
    complete=True
except http.client.IncompleteRead as exc:
    status,raw,complete=exc.status,exc.partial,False
print(json.dumps([complete,status,base64.b64encode(raw).decode()]))
"""
_REPORT = """
import base64,sys
with open('/app/.submission',sys.argv[1]) as out:
    out.write(base64.b64decode(sys.argv[2],validate=True))
"""
_HASH = """
import hashlib,os,sys
path='/app/.submission'
actual=hashlib.sha256(open(path,'rb').read()).hexdigest()
if actual != sys.argv[1]:
    raise ValueError('Transfer digest mismatch')
os.link(path,'/app/report.md')
os.unlink(path)
print(actual)
"""


async def _exec(environment, script, *args, user="investigator"):
    authority.deny_unbound("bridge")
    result = await environment.exec(
        command=shlex.join(["python", "-I", "-B", "-c", script, *args]),
        user=user, timeout_sec=20)
    if result.return_code or result.stderr:
        raise RuntimeError("Contained operation failed")
    return (result.stdout or "").strip()


def _receive(loop, environment, key):
    authority.deny_unbound("bridge")
    if not isinstance(key, str) or not re.fullmatch("D[0-9]{2,}", key):
        raise ValueError("Invalid document ID")
    future = asyncio.run_coroutine_threadsafe(_exec(environment, _REQUEST, key), loop)
    complete, status, encoded = json.loads(future.result())
    raw = base64.b64decode(encoded, validate=True)
    if complete is not True:
        error = RuntimeError("Incomplete response")
        error.status, error.partial = status, raw
        raise error
    if type(status) is not int or status not in (200, 404, 409):
        raise ValueError("Unexpected service response")
    return status, raw


class RelayAgent(BaseAgent):
    @staticmethod
    def name():
        return "text-relay"

    def version(self):
        return "1"

    async def setup(self, environment):
        authority.deny_unbound("bridge")
        if _callback is None or self.model_name or self.mcp_servers:
            raise RuntimeError("Expected a bound host relay without a model or tools")

    async def run(self, instruction, environment, context):
        global _callback
        authority.deny_unbound("bridge")
        binding, _callback = _callback, None
        if binding is None:
            raise RuntimeError("No fresh binding")
        callback, evidence = binding
        try:
            await self._transfer(environment, callback, instruction, evidence)
        except BaseException as exc:
            (evidence / "failure.txt").write_text(type(exc).__name__ + "\n")
            raise

    async def _transfer(self, environment, callback, instruction, evidence):
        authority.deny_unbound("bridge")
        loop = asyncio.get_running_loop()
        closed = threading.Event()
        cancelled = threading.Event()
        owner = None

        def request(key):
            if closed.is_set() or threading.current_thread() is not owner:
                raise RuntimeError("Closed or foreign relay request")
            try:
                return _receive(loop, environment, key)
            except BaseException:
                closed.set()
                raise

        def invoke():
            nonlocal owner
            owner = threading.current_thread()
            try:
                if cancelled.is_set():
                    raise RuntimeError("Cancelled relay")
                report = callback(trial, instruction.encode("utf-8"))
                if type(report) is not bytes:
                    raise TypeError("Expected submitted bytes")
                with (evidence / "submission.md").open("xb") as stream:
                    stream.write(report)
                if closed.is_set():
                    raise RuntimeError("Interrupted relay")
                return report
            finally:
                closed.set()

        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory)
            app = root / "app"
            app.mkdir()
            for dest, command, user, names in (
                (app, _PUBLIC, "investigator", {"read.py", "index.json"}),
                (root, _INITIAL, "root", {"state.json", "receipts.jsonl"}),
            ):
                data = json.loads(await _exec(environment, command, user=user))
                if set(data) != names:
                    raise ValueError("Unexpected file inventory")
                for k, v in data.items():
                    (dest / k).write_bytes(base64.b64decode(v, validate=True))
            trial = SimpleNamespace(app=app, state=root/"state.json", receipts=root/"receipts.jsonl",
                                    errors=root/"errors.jsonl",
                                    request=request, cancelled=cancelled)
            if (json.loads(trial.state.read_bytes()) != dict(actions=[], seen=[], order=[])
                    or trial.receipts.read_bytes()):
                raise RuntimeError("Non-pristine archive")
            # A single worker owns synchronous requests. Shielding it allows an
            # already admitted operation to finish under the container timeout.
            worker = asyncio.create_task(asyncio.to_thread(invoke))
            try:
                report = await asyncio.shield(worker)
            except asyncio.CancelledError:
                closed.set()
                cancelled.set()
                drain = asyncio.gather(worker, return_exceptions=True)
                while not drain.done():
                    try:
                        await asyncio.shield(drain)
                    except asyncio.CancelledError:
                        # Repeated cancellation must not release the temporary
                        # workspace while its synchronous callback is still live.
                        continue
                raise
            for offset in range(0, max(len(report), 1), 24000):
                chunk = base64.b64encode(report[offset:offset+24000]).decode()
                await _exec(environment, _REPORT, "ab" if offset else "xb", chunk)
            expected = hashlib.sha256(report).hexdigest()
            if await _exec(environment, _HASH, expected) != expected:
                raise RuntimeError("Report transfer mismatch")
