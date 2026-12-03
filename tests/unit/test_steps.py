from dataclasses import replace
from pathlib import Path

import pytest

from pillole.core.config import Settings
from pillole.core.state import State, StepRecord
from pillole.core.steps import (
    DagError,
    Listeners,
    RunListener,
    Runner,
    StepContext,
    StepDef,
    StepFailed,
    StepNotImplemented,
    StepResult,
    topo_order,
)
from pillole.core.workspace import Workspace


class Graph:
    """a → b → d, a → c → d. Each step writes `<name>.txt` from its inputs."""

    def __init__(self, tmp_path: Path, settings: Settings | None = None) -> None:
        self.ws = Workspace(tmp_path / "work", "w1")
        self.source = tmp_path / "source.txt"
        if not self.source.exists():
            self.source.write_text("v1")
        self.calls: list[str] = []
        self.fail: set[str] = set()
        self.missing: set[str] = set()
        self.c_enabled = True
        self.ctx = StepContext(self.ws, settings or Settings.load())

    def out(self, name: str) -> Path:
        return self.ws.dir / f"{name}.txt"

    def _step(self, name: str, deps: tuple[str, ...], sections: tuple[str, ...] = ()) -> StepDef:
        def run(ctx: StepContext) -> StepResult:
            self.calls.append(name)
            if name in self.missing:
                raise StepNotImplemented(name)
            if name in self.fail:
                raise RuntimeError("provider down")
            parts = [self.source.read_text()] + [self.out(d).read_text() for d in deps]
            self.out(name).write_text(name + "(" + ",".join(parts) + ")")
            return StepResult(cost_usd=0.5)

        def inputs(ctx: StepContext) -> list[Path]:
            return [self.source] if not deps else [self.out(d) for d in deps]

        return StepDef(name, run, deps, sections, inputs)

    def runner(self, listener: RunListener | None = None) -> Runner:
        self.ws.ensure()
        steps = [
            self._step("a", ()),
            self._step("b", ("a",), ("dub",)),
            replace(self._step("c", ("a",), ("blur",)), enabled=lambda _: self.c_enabled),
            self._step("d", ("b", "c")),
        ]
        return Runner(steps, self.ctx, listener)


def test_first_run_executes_all_then_everything_is_skipped(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    assert g.runner().run() == ["a", "b", "c", "d"]
    assert g.runner().run() == []


def test_config_change_invalidates_only_descendants(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.runner().run()
    g.ctx.settings = Settings.load(overrides={"blur": {"pad_pixels": 20}})
    assert g.runner().run() == ["c", "d"]


def test_input_change_invalidates_everything_downstream(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.runner().run()
    g.source.write_text("v2")
    assert g.runner().run() == ["a", "b", "c", "d"]


def test_failure_marks_failed_and_resume_skips_completed(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.fail = {"c"}
    with pytest.raises(StepFailed, match="provider down"):
        g.runner().run()
    state = State.load(g.ws.state)
    assert state.steps["b"].status == "done"
    assert state.steps["c"].status == "failed"
    assert state.steps["c"].error == "provider down"
    g.fail = set()
    g.calls.clear()
    assert g.runner().run() == ["c", "d"]


def test_step_left_running_by_a_kill_is_rerun(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    r = g.runner()
    r.run()
    r.state.steps["b"].status = "running"
    r.state.save(g.ws.state)
    assert g.runner().run() == ["b"]


def test_force_and_from_step(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.runner().run()
    assert g.runner().run(force=["b"]) == ["b"]
    assert g.runner().run(from_step="b") == ["b", "d"]
    with pytest.raises(DagError):
        g.runner().run(force=["nope"])


def test_until_runs_only_ancestors(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    assert g.runner().run(until="b") == ["a", "b"]
    assert g.runner().run() == ["c", "d"]


def test_disabled_step_is_skipped_and_dependents_still_run(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.c_enabled = False
    g.out("c").parent.mkdir(parents=True, exist_ok=True)
    g.out("c").write_text("placeholder")
    assert g.runner().run() == ["a", "b", "d"]
    assert State.load(g.ws.state).steps["c"].status == "skipped"
    g.c_enabled = True
    assert g.runner().run() == ["c", "d"]


def test_not_implemented_stops_cleanly(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.missing = {"c"}
    with pytest.raises(StepNotImplemented):
        g.runner().run()
    state = State.load(g.ws.state)
    assert [state.steps[n].status for n in "abc"] == ["done", "done", "pending"]
    assert "d" not in state.steps


def test_duration_cost_and_status_view(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    r = g.runner()
    r.run()
    state = State.load(g.ws.state)
    assert state.total_cost_usd == pytest.approx(2.0)
    assert all(rec.duration_seconds is not None for rec in state.steps.values())
    assert not any(v.stale for v in g.runner().statuses())
    g.source.write_text("v3")
    stale = {v.name for v in g.runner().statuses() if v.stale}
    assert stale == {"a", "b", "c", "d"}


def test_dag_errors() -> None:
    def noop(_: StepContext) -> None:
        return None

    with pytest.raises(DagError, match="Ciclo"):
        topo_order([StepDef("x", noop, ("y",)), StepDef("y", noop, ("x",))])
    with pytest.raises(DagError, match="sconosciuta"):
        topo_order([StepDef("x", noop, ("ghost",))])


def test_running_record_is_alive_only_while_its_process_exists() -> None:
    import os
    import socket
    import subprocess
    import sys

    from pillole.core.state import StepRecord

    host = socket.gethostname()
    assert StepRecord(status="running", pid=os.getpid(), host=host).alive()
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    assert not StepRecord(status="running", pid=dead.pid, host=host).alive()
    assert not StepRecord(status="running", pid=os.getpid(), host="other-machine").alive()
    assert not StepRecord(status="running").alive()  # state.json from before this field
    assert not StepRecord(status="done", pid=os.getpid(), host=host).alive()


def test_pid_and_host_are_cleared_when_steps_end(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.fail = {"c"}
    with pytest.raises(StepFailed):
        g.runner().run()
    state = State.load(g.ws.state)
    assert all(r.pid is None and r.host is None for r in state.steps.values())


def test_step_records_its_process_while_running(tmp_path: Path) -> None:
    import os

    g = Graph(tmp_path)
    seen: list[int | None] = []
    runner = g.runner()
    original = runner._steps[0].run

    def spy(ctx: StepContext) -> StepResult | None:
        seen.append(State.load(g.ws.state).steps["a"].pid)
        return original(ctx)

    runner._steps[0] = replace(runner._steps[0], run=spy)
    runner.run()
    assert seen == [os.getpid()]


def test_skipped_step_shows_no_old_duration(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    g.runner().run()
    g.c_enabled = False
    g.out("c").write_text("placeholder")
    g.runner().run()
    rec = State.load(g.ws.state).steps["c"]
    assert rec.status == "skipped" and rec.duration_seconds is None and rec.cost_usd == 0


def test_usage_and_details_are_recorded_even_when_a_step_fails(tmp_path: Path) -> None:
    from pillole.core import usage

    def spend(ctx: StepContext) -> StepResult:
        usage.add("llm_calls")
        usage.add("cost_usd", 0.25)
        return StepResult(details={"pills": 3})

    def spend_then_fail(ctx: StepContext) -> StepResult:
        usage.add("cost_usd", 0.5)
        raise RuntimeError("boom")

    ws = Workspace(tmp_path / "work", "w").ensure()
    ctx = StepContext(ws, Settings.load())
    with pytest.raises(StepFailed):
        Runner([StepDef("ok", spend), StepDef("ko", spend_then_fail, ("ok",))], ctx).run()
    state = State.load(ws.state)
    ok, ko = state.steps["ok"], state.steps["ko"]
    assert ok.usage == {"llm_calls": 1, "cost_usd": 0.25} and ok.details == {"pills": 3}
    assert ok.cost_usd == 0.25
    assert ko.status == "failed" and ko.cost_usd == 0.5  # money spent before the failure


def test_pending_predicts_what_run_executes(tmp_path: Path) -> None:
    g = Graph(tmp_path)
    assert g.runner().pending() == ["a", "b", "c", "d"]
    g.runner().run()
    assert g.runner().pending() == []
    assert g.runner().pending(force=["b"]) == ["b", "d"]
    assert g.runner().pending(from_step="c") == ["c", "d"]
    assert g.runner().pending(until="b", force=["a"]) == ["a", "b"]
    g.c_enabled = False
    assert g.runner().pending(force=["a"]) == ["a", "b", "d"]
    g.c_enabled = True
    g.source.write_text("v2")
    assert g.runner().pending() == g.runner().run()


def test_listener_sees_each_executed_step(tmp_path: Path) -> None:
    class Spy(RunListener):
        def __init__(self) -> None:
            self.events: list[tuple[str, str, str]] = []

        def step_started(self, name: str, record: StepRecord) -> None:
            self.events.append(("start", name, record.status))

        def step_finished(self, name: str, record: StepRecord) -> None:
            self.events.append(("done", name, record.status))

        def step_failed(self, name: str, record: StepRecord) -> None:
            self.events.append(("fail", name, record.status))

    g, spy = Graph(tmp_path), Spy()
    g.fail = {"c"}
    with pytest.raises(StepFailed):
        g.runner(Listeners(RunListener(), spy)).run()
    assert spy.events == [
        ("start", "a", "running"), ("done", "a", "done"),
        ("start", "b", "running"), ("done", "b", "done"),
        ("start", "c", "running"), ("fail", "c", "failed"),
    ]  # fmt: skip
