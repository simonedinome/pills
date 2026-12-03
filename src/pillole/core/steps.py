"""Step DAG with fingerprint-based skipping and resume.

A step's fingerprint covers its config sections, the content of the files it reads and the
fingerprints of its dependencies, so a change invalidates that step and its descendants only.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pillole.core.config import Settings
from pillole.core.state import State, StepRecord, utcnow
from pillole.core.usage import collect as collect_usage
from pillole.core.workspace import Workspace

_CHUNK = 1 << 20


class StepFailed(Exception):
    """A step failed; the message is user-facing (Italian)."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"Step '{step}' fallito: {message}")
        self.step = step


class StepNotImplemented(Exception):
    """The step exists in the graph but has no implementation yet."""

    def __init__(self, step: str) -> None:
        super().__init__(f"Step '{step}' non ancora implementato.")
        self.step = step


class DagError(Exception):
    """The step graph is malformed."""


@dataclass
class StepContext:
    workspace: Workspace
    settings: Settings
    video: Path | None = None
    presenter: str | None = None
    category: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StepResult:
    cost_usd: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)  # figures for the run log, no PII


def _always(_: StepContext) -> bool:
    return True


def _no_inputs(_: StepContext) -> list[Path]:
    return []


def _no_params(_: StepContext) -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class StepDef:
    name: str
    run: Callable[[StepContext], StepResult | None]
    deps: tuple[str, ...] = ()
    config_sections: tuple[str, ...] = ()
    inputs: Callable[[StepContext], list[Path]] = _no_inputs
    enabled: Callable[[StepContext], bool] = _always
    params: Callable[[StepContext], dict[str, Any]] = _no_params


class RunListener:
    """Hooks called by the Runner around each executed step (run log, progress, history)."""

    def step_started(self, name: str, record: StepRecord) -> None:
        return None

    def step_finished(self, name: str, record: StepRecord) -> None:
        return None

    def step_failed(self, name: str, record: StepRecord) -> None:
        return None


class Listeners(RunListener):
    """Fans the Runner's hooks out to several listeners, in order."""

    def __init__(self, *listeners: RunListener) -> None:
        self._all = listeners

    def step_started(self, name: str, record: StepRecord) -> None:
        for listener in self._all:
            listener.step_started(name, record)

    def step_finished(self, name: str, record: StepRecord) -> None:
        for listener in self._all:
            listener.step_finished(name, record)

    def step_failed(self, name: str, record: StepRecord) -> None:
        for listener in self._all:
            listener.step_failed(name, record)


@dataclass(frozen=True)
class StepStatusView:
    name: str
    record: StepRecord
    stale: bool


def file_digest(path: Path) -> str:
    if not path.exists():
        return "missing"
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def topo_order(steps: Iterable[StepDef]) -> list[StepDef]:
    by_name = {s.name: s for s in steps}
    order: list[StepDef] = []
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(name: str) -> None:
        if name in done:
            return
        if name in visiting:
            raise DagError(f"Ciclo nel grafo degli step su '{name}'")
        if name not in by_name:
            raise DagError(f"Dipendenza sconosciuta: '{name}'")
        visiting.add(name)
        for dep in by_name[name].deps:
            visit(dep)
        visiting.discard(name)
        done.add(name)
        order.append(by_name[name])

    for name in by_name:
        visit(name)
    return order


class Runner:
    def __init__(
        self, steps: Iterable[StepDef], ctx: StepContext, listener: RunListener | None = None
    ) -> None:
        self._steps = topo_order(steps)
        self._ctx = ctx
        self.listener = listener or RunListener()
        self._path = ctx.workspace.state
        self.state = State.load_or_new(self._path, ctx.workspace.webinar_id)
        self.executed: list[str] = []

    @property
    def names(self) -> list[str]:
        return [s.name for s in self._steps]

    def descendants(self, name: str) -> set[str]:
        if name not in self.names:
            raise DagError(f"Step sconosciuto: '{name}'")
        found = {name}
        for step in self._steps:
            if found.intersection(step.deps):
                found.add(step.name)
        return found

    def fingerprint(self, step: StepDef, upstream: dict[str, str]) -> str:
        if not step.enabled(self._ctx):
            return "skipped"
        payload = {
            "step": step.name,
            "config": {s: self._ctx.settings.section_hash(s) for s in step.config_sections},
            "inputs": {str(p): file_digest(p) for p in step.inputs(self._ctx)},
            "params": step.params(self._ctx),
            "upstream": {d: upstream.get(d, "none") for d in step.deps},
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def statuses(self) -> list[StepStatusView]:
        """Current state of every step, flagging done steps whose inputs have changed."""
        upstream: dict[str, str] = {}
        views = []
        for step in self._steps:
            fp = self.fingerprint(step, upstream)
            upstream[step.name] = fp
            rec = self.state.steps.get(step.name, StepRecord())
            stale = rec.status in ("done", "skipped") and rec.fingerprint != fp
            views.append(StepStatusView(step.name, rec, stale))
        return views

    def run(
        self,
        *,
        until: str | None = None,
        force: Iterable[str] = (),
        from_step: str | None = None,
    ) -> list[str]:
        """Run the graph in order and return the names of the steps actually executed.

        Raises StepFailed on failure and StepNotImplemented at the first missing step;
        in both cases state.json is saved and reflects every completed step.
        """
        forced = set(force)
        for name in forced:
            self.descendants(name)  # validates the name
        if from_step is not None:
            forced |= self.descendants(from_step)
        wanted = self._ancestors_of(until) if until else set(self.names)

        executed = self.executed = []
        upstream: dict[str, str] = {}
        for step in self._steps:
            if step.name not in wanted:
                continue
            fp = self.fingerprint(step, upstream)
            upstream[step.name] = fp
            rec = self.state.record(step.name)
            if fp == "skipped":
                self._finish(rec, "skipped", fp)
                continue
            if rec.status == "done" and rec.fingerprint == fp and step.name not in forced:
                continue
            self._execute(step, rec, fp)
            executed.append(step.name)
        return executed

    def pending(
        self,
        *,
        until: str | None = None,
        force: Iterable[str] = (),
        from_step: str | None = None,
    ) -> list[str]:
        """Steps a `run` with these arguments is expected to execute, in order (for forecasts).

        Steps that are out of date or forced, plus everything downstream of them (whose inputs
        will change); disabled steps are left out.
        """
        forced = set(force) | (self.descendants(from_step) if from_step else set())
        wanted = self._ancestors_of(until) if until else set(self.names)
        views = {v.name: v for v in self.statuses()}
        todo: set[str] = set()
        for step in self._steps:
            if step.name not in wanted or not step.enabled(self._ctx):
                continue
            rec = views[step.name].record
            up_to_date = rec.status == "done" and not views[step.name].stale
            if step.name in forced or not up_to_date or todo.intersection(step.deps):
                todo.add(step.name)
        return [s.name for s in self._steps if s.name in todo]

    def _ancestors_of(self, name: str) -> set[str]:
        by_name = {s.name: s for s in self._steps}
        if name not in by_name:
            raise DagError(f"Step sconosciuto: '{name}'")
        found: set[str] = set()
        stack = [name]
        while stack:
            current = stack.pop()
            if current not in found:
                found.add(current)
                stack.extend(by_name[current].deps)
        return found

    def _execute(self, step: StepDef, rec: StepRecord, fp: str) -> None:
        rec.status, rec.error, rec.fingerprint = "running", None, None
        rec.started_at, rec.finished_at, rec.duration_seconds = utcnow(), None, None
        rec.pid, rec.host = os.getpid(), socket.gethostname()
        self._save()
        self.listener.step_started(step.name, rec)
        start = time.monotonic()
        try:
            with collect_usage() as used:
                result = step.run(self._ctx) or StepResult()
        except StepNotImplemented:
            rec.status, rec.started_at, rec.pid, rec.host = "pending", None, None, None
            self._save()
            raise
        except Exception as exc:
            rec.status, rec.error, rec.pid, rec.host = "failed", str(exc), None, None
            rec.usage, rec.cost_usd = dict(used), used.get("cost_usd", 0.0)  # spent anyway
            rec.finished_at, rec.duration_seconds = utcnow(), time.monotonic() - start
            self._save()
            self.listener.step_failed(step.name, rec)
            if isinstance(exc, StepFailed):
                raise
            raise StepFailed(step.name, str(exc)) from exc
        rec.usage, rec.details = dict(used), result.details
        rec.cost_usd = used.get("cost_usd", result.cost_usd)
        rec.duration_seconds = time.monotonic() - start
        self._finish(rec, "done", fp)
        self.listener.step_finished(step.name, rec)

    def _finish(self, rec: StepRecord, status: Literal["done", "skipped"], fp: str) -> None:
        rec.status, rec.pid, rec.host = status, None, None
        if status == "skipped":  # nothing ran: drop figures left by an earlier run
            rec.duration_seconds, rec.cost_usd, rec.started_at = None, 0.0, None
            rec.usage, rec.details = {}, {}
        rec.fingerprint = fp
        rec.finished_at = utcnow()
        self._save()

    def _save(self) -> None:
        self._ctx.workspace.ensure()
        self.state.save(self._path)
