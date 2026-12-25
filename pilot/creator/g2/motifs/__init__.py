"""G2 corporate competition diagnostics."""
from .walk import PATTERNS, enumerate_candidates
from .screen import assess

__all__ = ["PATTERNS", "enumerate_candidates", "assess"]
