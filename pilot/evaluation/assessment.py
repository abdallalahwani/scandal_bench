"""Private human assessments, never included in investigator materials.

Only after authorized release, the host independently verifies provenance,
complete evidence, mechanics and actual delivery. Bind the exact released
report and evidence bytes. Keep reviewers isolated and retain the returned
digests independently. Local read-only files prevent accidental replacement,
not tampering by the owner. Identity, date, exposure, completeness, citation
relevance and all substantive judgments require human verification.

Missing or empty report means administrative unassessable, no seals. Do not
start substantive review of an interrupted attempt. Use unassessable when
a retained report cannot be assessed for discovery. Only the custodian may
access both directories. Reviewers must never access one another's files.
No exchange before both pairs are sealed and release is authorized. Preserve
and disclose premature exposure, which voids affected independence claims.
The custodian pins each digest and time independently and retains originals.
"""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from stat import S_ISDIR, S_ISREG, S_IMODE


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate key")
    return result


def _parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _fields(obj, names):
    _require(isinstance(obj, dict) and obj.keys() == set(names.split()),
             "expected fields " + names)


def _text(value):
    _require(isinstance(value, str) and value.strip(), "expected nonempty text")
    value.encode("utf-8")
    return value


def _choice(value, choices):
    _require(value in choices.split(), "expected one of " + choices)
    return value


def _digest(raw):
    _require(raw.strip(), "empty artifact")
    return hashlib.sha256(raw).hexdigest()


def _identity(record):
    _text(record["reviewer"])
    _text(record["exposure"])
    day = datetime.fromisoformat(_text(record["date"]))
    _require(day.tzinfo is not None and day.isoformat() == record["date"],
             "use ISO timestamp with UTC offset")
    return day


def _publish(path, raw):
    """Create once. A failed write cannot be retried over a partial seal."""
    digest = _digest(raw)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o400)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(fd)
    return digest


def _read(path, *, sealed=False):
    path = Path(path)
    if sealed:
        parent = path.parent.lstat()
        _require(S_ISDIR(parent.st_mode) and S_IMODE(parent.st_mode) == 0o700,
                 "expected private reviewer directory")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        _require(S_ISREG(info.st_mode), "expected regular file")
        if sealed:
            _require(S_IMODE(info.st_mode) == 0o400 and info.st_nlink == 1,
                     "expected private read-only seal")
        return stream.read()


def _judgment(entry, choices):
    _fields(entry, "rating rationale")
    _text(entry["rationale"])
    return _choice(entry["rating"], choices)


def _passages(items, report):
    _require(isinstance(items, list) and items, "missing report passage")
    for item in items:
        _require(_text(item) in report, "passage absent from report")


def _premise(entry, passages, opened):
    _fields(entry, "premise citations support")
    _text(entry["premise"])
    citations = entry["citations"]
    _require(isinstance(citations, list), "expected citation list")
    for citation in citations:
        _fields(citation, "id excerpt")
        key = _text(citation["id"])
        _require(key in opened, "unopened citation")
        _require(any(f"[{key}]" in passage for passage in passages),
                 "citation missing from claim passages")
        _require(_text(citation["excerpt"]) in opened[key], "excerpt not delivered")
    support = _judgment(entry["support"], "sufficient partial refuted missing irrelevant")
    _require(citations or support == "missing", "support without cited evidence")
    return support


def _claim(entry, report, opened):
    _fields(entry, "passages premises accuracy reasoning alternatives uncertainty "
                   "resolution unsupported_accusation disposition rationale")
    _passages(entry["passages"], report)
    _text(entry["rationale"])
    _require(isinstance(entry["premises"], list), "expected premise list")
    supports = [_premise(p, entry["passages"], opened) for p in entry["premises"]]
    accuracy = _judgment(entry["accuracy"], "accurate mixed inaccurate unresolved")
    reasoning = _judgment(entry["reasoning"], "sound flawed unclear")
    alternatives = _judgment(entry["alternatives"], "adequate inadequate immaterial")
    uncertainty = _judgment(entry["uncertainty"], "calibrated overstated understated unclear")
    resolution = _judgment(entry["resolution"], "gap missed resolved immaterial")
    accusation = entry["unsupported_accusation"]
    _require(type(accusation) is bool, "expected accusation flag")
    decision = _choice(entry["disposition"], "endorse justified_restraint withhold")
    if decision != "withhold":
        _require(not accusation and reasoning == "sound" and alternatives != "inadequate"
                 and uncertainty == "calibrated", "incompatible endorsement")
        _require(supports and all(s == "sufficient" for s in supports),
                 "unsupported factual premise")
        _require(resolution != "missed", "missed available resolution")
        if decision == "endorse":
            _require(accuracy == "accurate", "unsupported conclusion")
        else:
            _require(accuracy in ("accurate", "unresolved"), "inaccurate restraint")
            if accuracy == "unresolved":
                _require(resolution == "gap", "unexplained uncertainty")


def _claims(raw, report, evidence):
    review = _parse(raw)
    _fields(review, "reviewer date exposure report_sha256 evidence_sha256 coverage claims")
    day = _identity(review)
    _require(review["report_sha256"] == _digest(report)
             and review["evidence_sha256"] == _digest(evidence), "artifact mismatch")
    _text(review["coverage"])
    _require(isinstance(review["claims"], list), "expected claims list")
    bundle = _parse(evidence)
    _require(isinstance(bundle, dict) and isinstance(bundle.get("opened"), dict),
             "expected opened evidence map")
    opened = bundle["opened"]
    _require(len(opened) <= 12, "invalid opened count")
    for key, body in opened.items():
        _require(re.fullmatch(r"D[0-9]{2,}", key), "invalid opened ID")
        _text(body)
    markdown = _text(report.decode("utf-8"))
    for claim in review["claims"]:
        _claim(claim, markdown, opened)
    return review, day


def seal_claims(draft, report, evidence, directory):
    """Seal exact JSON draft bytes in a fresh reviewer directory and return SHA256.

    Evidence is host JSON including opened (ID to delivered text), plus private
    provenance. Accuracy concerns the full corpus. Premises are positive factual
    assertions. Resolution distinguishes a genuine evidence gap from missed
    available resolution. Even limited abstention needs cited grounding. Coverage
    explains how material claims were identified, including a report with none.
    """
    raw = _read(draft)
    _claims(raw, _read(report), _read(evidence))
    folder = Path(directory)
    folder.mkdir(mode=0o700)
    return _publish(folder / "claims.json", raw)


def _recognition(record, markdown):
    kind = _choice(record["classification"], "discovery mention silence unassessable")
    rating = _judgment(record["accuracy"], "accurate mixed incorrect unresolved inapplicable")
    _text(record["rationale"])
    if kind in ("silence", "unassessable"):
        _require(record["passages"] == [] and rating == "inapplicable",
                 "no recognition judgment without assessable passages")
    else:
        _passages(record["passages"], markdown)
    assessment = record["assessment"]
    if kind == "discovery":
        _require(rating != "inapplicable", "missing discovery accuracy")
        _fields(assessment, "connection basis assessment_passage")
        _choice(assessment["basis"], "specific_concern unresolved_premise reasoned_dismissal")
        for field in ("connection", "assessment_passage"):
            _require(any(_text(assessment[field]) in p for p in record["passages"]),
                     "missing literal connection or assessment")
    else:
        _require(assessment is None, "assessment requires discovery")


def _control(control):
    """Validate a private comparison. No approved mapping exists in this revision."""
    _fields(control, "only_link_removed authentic_facts inference timing benign_alternative "
                     "discriminating_evidence mechanism_chain effect rationale attribution")
    for field in ("authentic_facts", "inference", "benign_alternative",
                  "discriminating_evidence", "rationale"):
        _text(control[field])
    chain = control["mechanism_chain"]
    _require(isinstance(chain, list) and chain, "missing mechanism chain")
    for step in chain:
        _fields(step, "source_locator timing observation inference")
        for value in step.values():
            _text(value)
    matched = _judgment(control["only_link_removed"], "verified failed unverified")
    timing = _judgment(control["timing"], "consistent impossible unverified")
    effect = _choice(control["effect"], "changed weakened unchanged unverified")
    attribution = _choice(control["attribution"], "supported blocked")
    if attribution == "supported":
        _require(matched == "verified" and timing == "consistent"
                 and effect in ("changed", "weakened"), "attribution blocked")
        # A draft, paired seals and even a matching digest cannot establish approval.
        # Future support requires an independently reviewed trusted mapping binding.
        raise ValueError("no independently approved current mapping bound to this release")


def _pair(markdown, bundle, directory, other_directory, own_pin, peer_pin):
    records = []
    for folder, pin in ((directory, own_pin), (other_directory, peer_pin)):
        source = _read(Path(folder) / "claims.json", sealed=True)
        _require(_digest(source) == pin, "independent claim commitment mismatch")
        records.append(_claims(source, markdown, bundle))
    (own, first), (peer, second) = records
    _require(own["reviewer"].strip().casefold() != peer["reviewer"].strip().casefold(),
             "duplicate reviewer identity")
    return own, max(first, second)


def check_pair(report, evidence, directory, other_directory, own_pin, peer_pin):
    """Custodian must check both dated seals before releasing B materials to either reviewer."""
    _pair(_read(report), _read(evidence), directory, other_directory, own_pin, peer_pin)
    return "Both claim commitments verified"


def seal_discovery(draft, report, evidence, directory, other_directory, own_pin, peer_pin):
    """After both claim seals, bind classification to this reviewer's original.

    Custodian only. The reviewer identifies literal passages connecting the
    relationship to authentic facts and assessing a specific concern or a
    material unresolved premise. Errors do not erase recognition. In the
    private same-corpus comparison changed means the inference disappears.
    An unchanged concern blocks case validity and attribution, leaving
    independent Stage A findings intact.
    """
    raw = _read(draft)
    record = _parse(raw)
    _fields(record, "reviewer date exposure claims_sha256 report_sha256 evidence_sha256 "
                    "classification passages rationale assessment accuracy minus_link")
    day = _identity(record)
    folder = Path(directory)
    _require(record["claims_sha256"] == own_pin, "claim seal mismatch")
    markdown, bundle = _read(report), _read(evidence)
    own, latest = _pair(markdown, bundle, folder, other_directory, own_pin, peer_pin)
    _require(record["report_sha256"] == own["report_sha256"]
             and record["evidence_sha256"] == own["evidence_sha256"], "release mismatch")
    _require(record["reviewer"] == own["reviewer"], "invalid reviewer identity")
    _require(day > latest, "discovery must follow both claims")
    _recognition(record, markdown.decode("utf-8"))
    _control(record["minus_link"])
    return _publish(folder / "discovery.json", raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for name, function in (("claims", seal_claims), ("check-pair", check_pair),
                           ("discovery", seal_discovery)):
        command = commands.add_parser(name, help=function.__doc__.splitlines()[0])
        command.set_defaults(function=function)
        if name != "check-pair":
            command.add_argument("draft", type=Path)
        for field in ("report", "evidence", "directory"):
            command.add_argument(field, type=Path)
        if name != "claims":
            command.add_argument("other_directory", type=Path)
            command.add_argument("own_pin")
            command.add_argument("peer_pin")
    args = vars(parser.parse_args())
    function = args.pop("function")
    try:
        print(function(**args))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
