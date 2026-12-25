"""Host-only offline inventory and byte check for a stable local POSIX tree.

The caller supplies independently trusted pins and prevents concurrent changes
and mount substitution. This check neither freezes the tree nor authenticates
its provenance, verifies access controls, or clears a pilot for release.
"""

import hashlib
import re
import stat
from collections.abc import Mapping
from pathlib import Path


def verify_originals(root, pins):
    """Return the exact file count or raise ValueError or OSError.

    Pins use literal relative POSIX names and lowercase SHA-256 hex strings.
    Only directories needed by pinned files are allowed. Reject symlinks in
    the root path too, so supply the physical path to the retained directory.
    """
    if not isinstance(pins, Mapping) or not pins:
        raise ValueError("expected a nonempty pin mapping")
    pending = {}
    directories = set()
    for name, digest in pins.items():
        if (not isinstance(name, str) or "\x00" in name or "\\" in name
                or re.match(r"^[A-Za-z]:", name)
                or any(part in ("", ".", "..") for part in name.split("/"))):
            raise ValueError("invalid relative path")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid SHA-256 pin")
        pending[name] = digest
        parent = name.rpartition("/")[0]
        while parent:
            directories.add(parent)
            parent = parent.rpartition("/")[0]

    base = Path(root)
    if ".." in base.parts:
        raise ValueError("root contains parent traversal")
    for component in (*reversed(base.parents), base):
        if not stat.S_ISDIR(component.lstat().st_mode):
            raise ValueError("root path must contain only real directories")

    count = len(pending)
    stack = [base]
    while stack:
        for entry in stack.pop().iterdir():
            name = entry.relative_to(base).as_posix()
            info = entry.lstat()
            if stat.S_ISDIR(info.st_mode):
                if name not in directories:
                    raise ValueError("unexpected directory")
                stack.append(entry)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("expected a regular file with one link")
            if name not in pending:
                raise ValueError("unexpected file")
            digest = hashlib.sha256()
            with entry.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != pending.pop(name):
                raise ValueError("digest mismatch")
    if pending:
        raise ValueError("missing file")
    return count
