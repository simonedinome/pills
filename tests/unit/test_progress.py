import io
import logging
import time

import pytest
from rich.console import Console

from pillole.core import progress
from pillole.core.config import Settings
from pillole.core.estimate import forecast
from pillole.core.progress import LineReporter, Reporter, RichReporter, Task
from pillole.core.state import StepRecord

RUNNING = StepRecord(status="running")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(progress.time, "monotonic", c)
    return c


def test_task_rate_and_description(clock: Clock) -> None:
    t = Task(None, "sintesi", 300, "frasi")
    assert t.remaining() is None and t.describe() == "sintesi 0/300 frasi (0%)"
    clock.now += 60
    t.advance(100)
    assert t.remaining() == pytest.approx(120)  # 60 s for 100 → 120 s for the last 200
    assert t.describe() == "sintesi 100/300 frasi (33%)"
    assert Task(None, "OCR", 1590, "s").describe() == "OCR 0:00/26:30 (0%)"
    assert Task(None, "doppiaggio", 4).describe() == "doppiaggio (0%)"


def test_resumed_work_does_not_inflate_the_rate(clock: Clock) -> None:
    t = Task(None, "OCR", 1000, "s")
    t.resume_from(500)
    clock.now += 50
    t.follow()(600, True)
    assert t.remaining() == pytest.approx(200)  # 100 s of video in 50 s, 400 left


def test_task_outside_a_run_is_detached() -> None:
    with progress.task("x", 10) as t:
        t.advance()
    assert t.reporter is None and t.done == 1


def _reporter(steps: list[str]) -> Reporter:
    settings = Settings.load(overrides={"providers": {"stt": "gemini"}})
    r = Reporter(interval=3600)
    r.plan(steps, forecast(settings, 600, steps, pill_seconds=300))
    return r


def test_untracked_step_moves_with_its_forecast(clock: Clock) -> None:
    r = _reporter(["transcribe", "segment"])
    segment_fc = r._forecast_of("segment")
    r.step_started("transcribe", RUNNING)
    r.step_finished("transcribe", StepRecord(status="done"))
    r.step_started("segment", RUNNING)
    clock.now += segment_fc / 2
    assert r.step_fraction() == pytest.approx(0.5)
    assert r.step_remaining() == pytest.approx(segment_fc / 2)
    assert r.run_remaining() == pytest.approx(segment_fc / 2)
    clock.now += segment_fc * 3
    assert r.step_fraction() == 0.99 and r.step_remaining() == 0  # late, never "done"


def test_run_figures_combine_task_and_forecast(clock: Clock) -> None:
    r = _reporter(["transcribe", "dub", "render"])
    r.step_started("transcribe", RUNNING)
    r.step_finished("transcribe", StepRecord(status="done"))
    r.step_started("dub", RUNNING)
    bar = r.start_task("doppiaggio", 10, "frasi")
    clock.now += 30
    bar.advance(5)
    assert r.step_remaining() == pytest.approx(30)
    assert r.run_remaining() == pytest.approx(30 + r._forecast_of("render"))
    line = r.line()
    assert line.startswith("[2/3 dub] doppiaggio 5/10 frasi (50%)")
    assert "step ~30 s" in line and "rimanenti" in line
    bar.close()
    assert r.task is None


def test_line_reporter_writes_periodic_lines(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="pillole.core.progress")
    r = LineReporter(interval=0.01)
    r.plan(["segment"], None)
    with r.active():
        r.step_started("segment", RUNNING)
        with progress.task("analisi", 4, "parti") as t:
            t.advance(2)
            time.sleep(0.1)
    lines = [rec.getMessage() for rec in caplog.records]
    assert any(m.startswith("[1/1 segment] analisi 2/4 parti (50%)") for m in lines)
    assert progress._current is None


def test_rich_reporter_draws_bars_and_logs_above_them() -> None:
    out = io.StringIO()
    console = Console(file=out, force_terminal=True, width=120)
    progress.setup_terminal(False, interactive=True, console=console)
    try:
        r = progress.reporter()
        assert isinstance(r, RichReporter)
        r.plan(["dub"], None)
        with r.active():
            r.step_started("dub", RUNNING)
            with progress.task("sintesi", 4, "frasi") as t:
                t.advance()
                logging.getLogger("pillole.test").info("riga di log")
                logging.getLogger("pillole.test").warning("attenzione qui")
                r._bars.refresh()  # type: ignore[union-attr]
        text = out.getvalue()
        assert "riga di log" in text and "ATTENZIONE: attenzione qui" in text
        assert "Run" in text and "sintesi 1/4 frasi" in text
    finally:
        progress.setup_terminal(False, interactive=False)
    assert isinstance(progress.reporter(), LineReporter)
