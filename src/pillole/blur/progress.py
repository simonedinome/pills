"""Periodic progress lines for long OCR passes (blur detect and leak check)."""

from __future__ import annotations

import logging
import time

log = logging.getLogger("pillole.blur")
EVERY_SECONDS = 30.0


def _clock(seconds: float) -> str:
    m, s = divmod(int(max(seconds, 0)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Progress:
    """Log `label t / duration (pct), N frame analizzati, ETA` at most every EVERY_SECONDS."""

    def __init__(self, label: str, duration: float, start_t: float = 0.0, frames: int = 0) -> None:
        self.label, self.duration = label, duration
        self.start_t, self.frames = start_t, frames
        self.started = time.monotonic()
        self.last_log = self.started

    def update(self, t: float, analysed: bool) -> None:
        self.frames += analysed
        now = time.monotonic()
        if now - self.last_log < EVERY_SECONDS:
            return
        self.last_log = now
        done = t - self.start_t
        eta = (now - self.started) / done * (self.duration - t) if done > 0 else 0.0
        pct = 100 * t / self.duration if self.duration else 100.0
        log.info("blur: %s %s / %s (%.0f%%), %d frame analizzati, ETA ~%s min",
                 self.label, _clock(t), _clock(self.duration), pct, self.frames,
                 max(1, round(eta / 60)))  # fmt: skip
