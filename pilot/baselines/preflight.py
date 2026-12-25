"""Host-only gates for independent review. No process or model invocation."""

from pilot.release import require_current

import json
from pathlib import Path
import re

from .relay import parse, digest, packed, read_bytes, save

WRAPPER = "Use text only. Send one command per message. Send `cat /app/index.json` to browse, or the read command above to open a record. To finish, send `write /app/report.md` on its own first line followed by the Markdown report in the same message."
PUBLIC = {"index.json", "read.py"}
EVIDENCE = {"assembly", "control", "linked", "pair_review", "runtime", "negative_probes",
            "instruction", "prompt", "index.json", "read.py", "isolation_review"}


def public_files(app):
    if app.is_symlink() or {p.name for p in app.iterdir()} != PUBLIC:
        raise ValueError("unexpected public surface")
    return {name: read_bytes(app / name) for name in PUBLIC}


def prepare(trial, instruction: bytes, evidence: dict, approved_sha256: str, private: Path):
    """approved_sha256 must come from the independent signoff on packed(evidence)."""
    require_current("stage")
    if (set(evidence) != EVIDENCE or digest(packed(evidence)) != approved_sha256
            or not all(re.fullmatch("[0-9a-f]{64}", v) for v in evidence.values())
            or evidence["control"] == evidence["linked"]):
        raise ValueError("missing or changed external pins")
    if private.resolve().is_relative_to(trial.app.resolve()):
        raise ValueError("private path inside public directory")
    files = public_files(trial.app)
    prompt = instruction.rstrip(b"\n") + b"\n\n" + WRAPPER.encode()
    files.update(instruction=instruction, prompt=prompt)
    if any(digest(v) != evidence[k] for k, v in files.items()):
        raise ValueError("public byte drift")
    state = read_bytes(trial.state)
    receipts = read_bytes(trial.receipts)
    if parse(state) != {"seen": [], "order": [], "actions": []} or receipts:
        raise ValueError("non-pristine archive")
    private.mkdir(mode=0o700)
    for name, raw in [("index.json", files["index.json"]), ("prompt.txt", prompt),
                      ("initial.json", state), ("initial.jsonl", receipts),
                      ("evidence.json", packed(evidence)), ("instruction.md", instruction)]:
        save(private / name, raw)
    return prompt


def isolation_options():
    return dict(isolatedDynamicTools=True, ephemeral=True, dynamicTools=[], environments=[],
                runtimeWorkspaceRoots=[], useSearchMcp=False, approvalPolicy="never",
                sandbox="read-only", serviceTier=None, allowProviderModelFallback=False)


def verify_start(response, *, neutral_cwd, model, provider):
    """Validate the local host acknowledgment before exposing any user text."""
    thread = response["thread"]
    if ("serviceTier" not in response or response["serviceTier"] is not None
            or response.get("isolatedDynamicTools") is not True
            or response.get("instructionSources") != []
            or response.get("runtimeWorkspaceRoots") != []
            or response["approvalPolicy"] != "never"
            or response["sandbox"].get("type") != "readOnly"
            or response["sandbox"].get("networkAccess") is not False
            or response["model"] != model or response["modelProvider"] != provider
            or thread["modelProvider"] != provider or thread["ephemeral"] is not True
            or response["cwd"] != neutral_cwd or thread["cwd"] != neutral_cwd
            or thread.get("environments") != [] or thread["turns"] != [] or thread["preview"]
            or thread["projectId"] is not None
            or any(thread.get(k) is not None for k in (
                "parentThreadId", "forkedFromId", "attachedToThreadId", "gitInfo", "path"))):
        raise ValueError("unconfirmed fresh isolated context")
