"""The historical exercises have no eligible operations or release bindings."""


def deny_legacy():
    try:
        from pilot.release import require_current
        require_current("legacy")
    except (ImportError, PermissionError):
        pass
    # No future policy return value can re-enable a retired entry point.
    raise PermissionError("This exercise is permanently retired.")
