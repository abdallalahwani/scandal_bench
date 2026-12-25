"""Admission policy for retired or unbound Harbor interfaces."""

from typing import NoReturn


def deny_unbound(stage: str) -> NoReturn:
    """Consult current policy, never upgrade a retired API to a release.

    These interfaces lack independently bound mapping, input, code, assembly
    and release evidence. Even a future policy success cannot revive them.
    """
    try:
        from pilot.release import require_current
    except ImportError as exc:
        raise PermissionError("Current release authority unavailable") from exc
    require_current(stage)
    raise PermissionError("Retired or unbound Harbor route")
