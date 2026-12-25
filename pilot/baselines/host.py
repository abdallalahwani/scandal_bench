"""Trusted host handoff. No CLI, credentials, launch default or fallback."""

from pilot.release import require_current

from contextlib import contextmanager
from pathlib import Path
import subprocess
from threading import Event, Thread
from time import monotonic

from .preflight import prepare, public_files
from .protocol import drive
from .relay import Relay, digest, packed, read_bytes, save


_TIMEOUT = 1800


def _active(trial, private):
    cancelled = getattr(trial, "cancelled", None)
    if cancelled is not None and cancelled.is_set():
        save(private / "cancelled", b"")
        raise RuntimeError("cancelled handoff")


def handoff(trial, private, *, release, release_digest, evidence, instruction, records,
            reader, open_channel):
    """Call once inside the trusted session. Independent approval covers all release fields.

    Caller supplies the externally verified release digest, channel factory and a
    pre-approved imported reader. The runner owns drain and seal even on failure.
    """
    require_current("handoff")
    if (digest(packed(release)) != release_digest
            or set(release) != {"authorization", "evidence", "neutral_cwd", "model", "plan", "serviceTier"}
            or release["serviceTier"] is not None
            or release["authorization"]["assembly"] != evidence["assembly"]
            or release["evidence"] != digest(packed(evidence))):
        raise ValueError("unapproved handoff")
    prompt = prepare(trial, instruction, evidence, release["evidence"], private)
    save(private / "release.json", packed(release))
    relay = Relay(private, prompt, read_bytes(private / "index.json"), trial.request,
                  reader.display, reader.search_output, records=records,
                  approved_sha256=release["evidence"])
    cwd = Path(release["neutral_cwd"])
    if (not cwd.is_absolute() or cwd.is_symlink() or cwd.stat().st_mode & 0o077
            or any(cwd.iterdir()) or any((parent/".git").exists() for parent in (cwd, *cwd.parents))
            or any(digest(v) != evidence[k] for k, v in public_files(trial.app).items())
            or read_bytes(trial.state) != read_bytes(private/"initial.json")
            or read_bytes(trial.receipts) or trial.errors.exists()):
        raise ValueError("handoff drift")
    channel = None
    complete = False
    try:
        _active(trial, private)
        with open_channel(cwd, cancelled=getattr(trial, "cancelled", None)) as channel:
            drive(channel, relay, neutral_cwd=str(cwd), model=release["model"],
                  plan=release["plan"], authorization=release["authorization"],
                  cancelled=getattr(trial, "cancelled", None))
        _active(trial, private)
        complete = True
    finally:
        usage = getattr(channel, "usage", [])
        counters = None
        if usage:
            total = usage[-1]["total"]
            counters = dict(input_tokens=total["inputTokens"],
                            cached_input_tokens=total["cachedInputTokens"],
                            output_tokens=total["outputTokens"])
        save(private / "channel.json", packed(dict(complete=complete, counters=counters)))


@contextmanager
def local_stdio(cwd, *, executable, binary_sha256, home, adapter, cancelled=None):
    """Host-only stdio process factory. Requires independently cleared local settings.

    The normal subscription login belongs to the host. Never import keys, project
    configuration, alternate providers, or an inherited process environment here.
    """
    require_current("stdio")
    if (not executable.is_absolute() or digest(executable.read_bytes()) != binary_sha256
            or not home.is_absolute()):
        raise ValueError("unapproved local executable or home")
    command = [str(executable), "app-server", "--stdio", "--forced-login-method", "chatgpt",
               "--strict-config", "-c", "analytics.enabled=false"]
    if cancelled is not None and cancelled.is_set():
        raise RuntimeError("cancelled before startup")
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=cwd, shell=False, close_fds=True,
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin"}) as process:
        finished = Event()
        expired = Event()
        end = monotonic() + _TIMEOUT

        def guard():
            while not finished.wait(min(0.1, max(0, end - monotonic()))):
                if monotonic() >= end or (cancelled is not None and cancelled.is_set()):
                    expired.set()
                    process.kill()
                    return

        deadline = Thread(target=guard)
        deadline.start()
        try:
            channel = adapter(process.stdout, process.stdin)
            def require_active():
                if expired.is_set() or monotonic() >= end:
                    raise TimeoutError("transport expired")
                if cancelled is not None and cancelled.is_set():
                    raise RuntimeError("cancelled channel")

            channel.require_active = require_active
            require_active()
            yield channel
            require_active()
            process.stdin.close()
            channel.finish()
        finally:
            finished.set()
            deadline.join()
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            if expired.is_set():
                raise TimeoutError("transport expired or cancelled")
            if process.returncode:
                raise RuntimeError("local channel failed")


def bridge_callback(private, **approved):
    """Bind once to Harbor's synchronous callback. No commands or text from operators."""
    require_current("bridge")
    used = False

    def submit(trial, instruction):
        nonlocal used
        require_current("handoff")
        if used:
            raise RuntimeError("handoff already attempted")
        used = True
        if instruction != approved["instruction"]:
            raise ValueError("Harbor instruction drift")
        handoff(trial, private, **approved)
        report = read_bytes(private / "report.md")
        _active(trial, private)
        return report

    return submit
