"""Live progress of a run: rich bars on an interactive terminal, a line every 30 s otherwise.

Steps report work through `task(label, total, unit)`, which is a no-op outside a run. Steps that
do not report (one long API call) show progress against their forecast. Remaining time is
elapsed / done × left within the current task, plus the forecast of the steps still to start.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import TracebackType

from rich.console import Console
from rich.progress import BarColumn, Progress, TaskID, TextColumn

from pillole.core.estimate import Forecast, clock
from pillole.core.runlog import ConsoleFormatter, configure_console
from pillole.core.state import StepRecord
from pillole.core.steps import RunListener

log = logging.getLogger(__name__)

LINE_EVERY_SECONDS = 30.0
MIN_ELAPSED_FOR_ETA = 3.0  # seconds of a task before its own rate is trusted

_current: Reporter | None = None


class Task:
    """Work units of one phase of a step (chunks, frames, sentences, seconds of video)."""

    def __init__(self, reporter: Reporter | None, label: str, total: float, unit: str = "") -> None:
        self.reporter, self.label, self.total, self.unit = reporter, label, max(total, 0.0), unit
        self.done = self.initial = 0.0
        self.started = time.monotonic()
        self._lock = threading.Lock()

    def advance(self, amount: float = 1.0) -> None:
        with self._lock:
            self.done += amount

    def update(self, done: float) -> None:
        self.done = done

    def follow(self, base: float = 0.0) -> Callable[..., None]:
        """Per-frame callback `(t, ...)` that sets progress to `base + t`."""

        def set_to(t: float, *_: object) -> None:
            self.done = base + t

        return set_to

    def resume_from(self, done: float) -> None:
        """Work already done before this run (resumed OCR): excluded from the rate."""
        self.done = self.initial = done

    @property
    def fraction(self) -> float:
        return min(self.done / self.total, 1.0) if self.total > 0 else 0.0

    def remaining(self) -> float | None:
        elapsed, done = time.monotonic() - self.started, self.done - self.initial
        if elapsed < MIN_ELAPSED_FOR_ETA or done <= 0:
            return None
        return elapsed / done * max(self.total - self.done, 0.0)

    def describe(self) -> str:
        if not self.unit:
            return f"{self.label} ({self.fraction:.0%})"
        if self.unit == "s":
            amount = f"{_mmss(self.done)}/{_mmss(self.total)}"
        else:
            amount = f"{self.done:.0f}/{self.total:.0f}" + (f" {self.unit}" if self.unit else "")
        return f"{self.label} {amount} ({self.fraction:.0%})"

    def close(self) -> None:
        if self.reporter is not None:
            self.reporter.end_task(self)

    def __enter__(self) -> Task:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:  # fmt: skip
        self.close()


def task(label: str, total: float, unit: str = "") -> Task:
    """A progress task bound to the active run, or a detached one (no output) outside runs."""
    reporter = _current
    if reporter is None:
        return Task(None, label, total, unit)
    return reporter.start_task(label, total, unit)


def _mmss(seconds: float) -> str:
    m, s = divmod(int(max(seconds, 0)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Reporter(RunListener):
    """Tracks the run (plan, forecast, current step and task) and writes a periodic line."""

    def __init__(self, interval: float = LINE_EVERY_SECONDS, level: int = logging.INFO) -> None:
        self.interval, self.level = interval, level
        self.steps: list[str] = []
        self.forecast: Forecast | None = None
        self.step: str | None = None
        self.task: Task | None = None
        self.finished: set[str] = set()
        self.run_started = self.step_started_at = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # plan and lifecycle -----------------------------------------------------------------

    def plan(self, steps: list[str], forecast: Forecast | None) -> None:
        self.steps, self.forecast = steps, forecast
        self.run_started = time.monotonic()

    @contextmanager
    def active(self) -> Iterator[Reporter]:
        global _current
        previous, _current = _current, self
        self.start()
        try:
            yield self
        finally:
            self.stop()
            _current = previous

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pillole-progress", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                if self.step is not None:
                    log.log(self.level, "%s", self.line())
            except Exception:  # noqa: BLE001 - a progress line must never stop the run
                log.debug("riga di avanzamento non scritta", exc_info=True)

    # RunListener ------------------------------------------------------------------------

    def step_started(self, name: str, record: StepRecord) -> None:
        self.step, self.task, self.step_started_at = name, None, time.monotonic()

    def step_finished(self, name: str, record: StepRecord) -> None:
        self.finished.add(name)
        self.step, self.task = None, None

    def step_failed(self, name: str, record: StepRecord) -> None:
        self.step, self.task = None, None

    def start_task(self, label: str, total: float, unit: str) -> Task:
        self.task = Task(self, label, total, unit)
        return self.task

    def end_task(self, task: Task) -> None:
        if self.task is task:
            self.task = None

    # figures ----------------------------------------------------------------------------

    def _forecast_of(self, name: str) -> float:
        est = self.forecast.step(name) if self.forecast else None
        return est.seconds if est else 0.0

    def step_fraction(self) -> float:
        """Progress of the current step: its task if it has one, else time against forecast."""
        task = self.task  # read once: the run thread may clear it at any moment
        if task is not None and task.total > 0:
            return task.fraction
        expected = self._forecast_of(self.step) if self.step else 0.0
        if expected <= 0:
            return 0.0
        return min((time.monotonic() - self.step_started_at) / expected, 0.99)

    def step_remaining(self) -> float | None:
        step, task = self.step, self.task
        if step is None:
            return None
        if task is not None and (left := task.remaining()) is not None:
            return left
        expected = self._forecast_of(step)
        return max(expected - (time.monotonic() - self.step_started_at), 0.0) if expected else None

    def run_remaining(self) -> float | None:
        if self.forecast is None:
            return None
        later = sum(self._forecast_of(s) for s in self.steps
                    if s not in self.finished and s != self.step)  # fmt: skip
        return later + (self.step_remaining() or 0.0)

    def run_fraction(self) -> float:
        total = sum(self._forecast_of(s) for s in self.steps)
        if total <= 0:
            done = len(self.finished) + (self.step_fraction() if self.step else 0.0)
            return done / len(self.steps) if self.steps else 0.0
        done = sum(self._forecast_of(s) for s in self.finished if s in self.steps)
        if self.step is not None:
            done += self.step_fraction() * self._forecast_of(self.step)
        return min(done / total, 1.0)

    def position(self) -> str:
        step = self.step
        if step is None or step not in self.steps:
            return ""
        return f"{self.steps.index(step) + 1}/{len(self.steps)} {step}"

    def line(self) -> str:
        parts = [f"[{self.position()}]"]
        task = self.task
        parts.append(task.describe() if task else
                     f"in corso da {clock(time.monotonic() - self.step_started_at)}")  # fmt: skip
        step_left, run_left = self.step_remaining(), self.run_remaining()
        tail = []
        if step_left is not None:
            tail.append(f"step ~{clock(step_left)}")
        if run_left is not None:
            tail.append(f"run ~{clock(run_left)} rimanenti")
        return " ".join(parts) + (" · " + " · ".join(tail) if tail else "")


class LineReporter(Reporter):
    """Non-interactive output (nohup, redirect to file): one line every 30 s."""


class RichReporter(Reporter):
    """Interactive terminal: an overall bar and a bar for the current step, above the logs."""

    def __init__(self, console: Console, interval: float = LINE_EVERY_SECONDS) -> None:
        super().__init__(interval, level=logging.DEBUG)  # periodic lines go to the run log only
        self.console = console
        self._bars: _Bars | None = None

    def start(self) -> None:
        super().start()
        self._bars = _Bars(self)
        self._bars.start()

    def stop(self) -> None:
        if self._bars is not None:
            self._bars.stop()
            self._bars = None
        super().stop()


class _Bars(Progress):
    """Rich progress whose rows are recomputed from the reporter at every refresh."""

    def __init__(self, reporter: RichReporter) -> None:
        self._reporter = reporter
        self._rows: tuple[TaskID, TaskID] | None = None
        super().__init__(
            TextColumn("{task.description}"), BarColumn(bar_width=30),
            TextColumn("{task.percentage:>3.0f}%"), TextColumn("{task.fields[eta]}"),
            console=reporter.console, refresh_per_second=4, transient=True,
        )  # fmt: skip
        self._rows = (self.add_task("Run", total=1.0, eta=""), self.add_task("", total=1.0, eta=""))

    def get_renderables(self):  # type: ignore[no-untyped-def]
        if self._rows is not None:
            try:
                self._sync(*self._rows)
            except Exception:  # noqa: BLE001 - keep the last frame rather than kill the display
                log.debug("barre di avanzamento non aggiornate", exc_info=True)
        yield from super().get_renderables()

    def _sync(self, run_row: TaskID, step_row: TaskID) -> None:
        r = self._reporter
        elapsed = clock(time.monotonic() - r.run_started)
        run_left = r.run_remaining()
        run_eta = f"{elapsed} trascorsi" + (f" · ~{clock(run_left)} rimanenti"
                                            if run_left is not None else "")  # fmt: skip
        title = f"Run  [{r.position()}]" if r.step else "Run"
        self.update(run_row, completed=r.run_fraction(), description=title, eta=run_eta)
        if r.step is None:
            self.update(step_row, completed=0, description="", eta="", visible=False)
        else:
            task = r.task
            label = task.describe() if task else f"{r.step} (in corso)"
            left = r.step_remaining()
            eta = f"~{clock(left)}" if left is not None else ""
            self.update(step_row, completed=r.step_fraction(), description=f"  {label}",
                        eta=eta, visible=True)  # fmt: skip


class _RichLogHandler(logging.Handler):
    """Log lines printed through the rich console, so they scroll above the live bars."""

    def __init__(self, console: Console) -> None:
        super().__init__()
        self.console = console

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.console.print(self.format(record), markup=False, highlight=False,
                               soft_wrap=True)  # fmt: skip
        except Exception:  # noqa: BLE001 - logging must never break the run
            self.handleError(record)


_console: Console | None = None


def setup_terminal(verbose: bool, *, interactive: bool | None = None,
                   console: Console | None = None) -> None:  # fmt: skip
    """Console logging for the CLI; bars are used only when stderr is a terminal."""
    global _console
    if interactive is None:
        interactive = sys.stderr.isatty()
    if not interactive:
        _console = None
        configure_console(verbose)
        return
    _console = console or Console(stderr=True)
    handler = _RichLogHandler(_console)
    handler.setFormatter(ConsoleFormatter())
    configure_console(verbose, handler)


def reporter() -> Reporter:
    """The reporter matching the terminal set up by `setup_terminal`."""
    return RichReporter(_console) if _console is not None else LineReporter()
