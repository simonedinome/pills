"""Retry with exponential backoff for transient provider errors."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from pillole.core.steps import StepFailed

log = logging.getLogger(__name__)

MAX_RETRIES = 3


class TransientError(Exception):
    """A provider error worth retrying (timeout, 429, 5xx)."""


def retry[T](
    fn: Callable[[], T],
    *,
    step: str,
    retries: int = MAX_RETRIES,
    base_delay: float = 1.0,
    retry_on: tuple[type[BaseException], ...] = (TransientError,),
    sleep: Callable[[float], None] | None = None,
) -> T:
    """Call `fn`, retrying up to `retries` times on `retry_on` errors with 1x, 2x, 4x… delays.

    Non-retryable errors propagate unchanged; exhausted retries raise StepFailed.
    """
    for attempt in range(retries + 1):
        try:
            return fn()
        except retry_on as exc:
            if attempt == retries:
                raise StepFailed(
                    step, f"errore del provider dopo {retries + 1} tentativi: {exc}"
                ) from exc
            delay = base_delay * 2**attempt
            log.warning("%s: tentativo %d fallito (%s), riprovo tra %.1fs",
                        step, attempt + 1, type(exc).__name__, delay)  # fmt: skip
            (sleep or time.sleep)(delay)
    raise AssertionError("unreachable")


class ProviderError(Exception):
    """A permanent provider error (bad key, bad request): not retried."""
