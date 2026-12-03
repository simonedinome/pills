"""Persistent per-webinar step state (`state.json`)."""

from __future__ import annotations

import os
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from pillole.core.artifacts import Artifact

StepStatus = Literal["pending", "running", "done", "failed", "skipped"]


def utcnow() -> datetime:
    return datetime.now(UTC)


class StepRecord(BaseModel):
    status: StepStatus = "pending"
    fingerprint: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    cost_usd: float = 0.0
    error: str | None = None
    usage: dict[str, float] = Field(default_factory=dict)  # API calls, seconds, tokens, cost
    details: dict[str, Any] = Field(default_factory=dict)  # step figures, never personal data
    pid: int | None = None  # process running the step, while status is "running"
    host: str | None = None

    def alive(self) -> bool:
        """True if the step is running now: status "running" and its process still exists here."""
        if self.status != "running" or self.pid is None or self.host != socket.gethostname():
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # exists, owned by another user
        return True


class State(Artifact):
    webinar_id: str
    video: str | None = None
    presenter: str | None = None
    category: str | None = None
    cli_overrides: dict[str, Any] = Field(default_factory=dict)
    steps: dict[str, StepRecord] = Field(default_factory=dict)

    @classmethod
    def load_or_new(cls, path: Path, webinar_id: str) -> State:
        return cls.load(path) if path.exists() else cls(webinar_id=webinar_id)

    def record(self, step: str) -> StepRecord:
        return self.steps.setdefault(step, StepRecord())

    @property
    def total_cost_usd(self) -> float:
        return sum(r.cost_usd for r in self.steps.values())
