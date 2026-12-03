"""Usage collected while a step runs: API calls, audio seconds, tokens and their cost.

Providers call `add()`; the Runner opens a collector around each step with `collect()`. A single
process-wide collector (not a context variable) so worker threads (parallel TTS) report too.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

_lock = threading.Lock()
_current: dict[str, float] | None = None


def add(key: str, amount: float = 1.0) -> None:
    with _lock:
        if _current is not None:
            _current[key] = _current.get(key, 0.0) + amount


@contextmanager
def collect() -> Iterator[dict[str, float]]:
    """Collect usage into the yielded dict until the block ends."""
    global _current
    bucket: dict[str, float] = {}
    with _lock:
        previous, _current = _current, bucket
    try:
        yield bucket
    finally:
        with _lock:
            _current = previous
