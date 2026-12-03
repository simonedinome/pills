"""Pipeline: wires the step graph to settings and a webinar workspace.

Step graph: probe → transcribe → segment → dub → render → blur_check, probe → blur_detect → render.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pillole.blur import step as blur_step
from pillole.core import estimate
from pillole.core.config import Settings
from pillole.core.estimate import Forecast, History, HistoryRecorder, Units
from pillole.core.probe import SourceInfo, probe
from pillole.core.progress import Reporter
from pillole.core.runlog import (
    OUTCOME_DONE,
    OUTCOME_FAILED,
    OUTCOME_INTERRUPTED,
    OUTCOME_STOPPED,
    RunLog,
)
from pillole.core.state import State
from pillole.core.steps import (
    Listeners,
    RunListener,
    Runner,
    StepContext,
    StepDef,
    StepNotImplemented,
    StepResult,
    StepStatusView,
)
from pillole.core.workspace import Workspace
from pillole.dub import step as dub_step
from pillole.render import step as render_step
from pillole.segment import step as segment_step
from pillole.segment.model import Segments
from pillole.transcribe import step as transcribe_step

log = logging.getLogger(__name__)

DEFAULT_WORK_ROOT = Path("work")

STT_KEYS = ("providers.stt", "azure.stt_locale", "elevenlabs.stt_model", "gemini.stt_model")
LLM_KEYS = ("providers.llm", "gemini.llm_model")
TTS_KEYS = (
    "providers.tts",
    "azure.tts_voice",
    "elevenlabs.tts_model",
    "elevenlabs.tts_voice_id",
    "gemini.tts_model",
    "gemini.tts_voice",
)
BLUR_DETECT_KEYS = (
    "blur.categories",
    "blur.keep_visible",
    "blur.sample_fps",
    "blur.motion_fps",
    "blur.pad_seconds",
    "blur.pad_pixels",
    "blur.ocr_engine",
    "providers.pii",
)


class PipelineError(Exception):
    """User-facing pipeline error (Italian message)."""


@dataclass(frozen=True)
class RunOutcome:
    executed: list[str]
    stopped_at: str | None = None
    forecast: Forecast | None = None
    log: Path | None = None


def _run_probe(ctx: StepContext) -> StepResult:
    assert ctx.video is not None
    probe(ctx.video).save(ctx.workspace.source)
    return StepResult()


def build_steps() -> list[StepDef]:
    """The full step graph. Unimplemented steps raise StepNotImplemented when reached."""

    def blur_on(ctx: StepContext) -> bool:
        return ctx.settings.blur.enabled

    def english(ctx: StepContext) -> bool:
        return "en" in ctx.settings.languages

    def ws(ctx: StepContext) -> Workspace:
        return ctx.workspace

    return [
        StepDef("probe", _run_probe, inputs=lambda c: [c.video] if c.video else []),
        StepDef(
            "transcribe", transcribe_step.run, ("probe",), STT_KEYS,
            inputs=lambda c: [ws(c).source],
        ),
        StepDef(
            "segment", segment_step.run, ("transcribe",), ("segment", *LLM_KEYS),
            inputs=lambda c: [ws(c).transcript],
        ),
        StepDef(
            "blur_detect", blur_step.run, ("probe",), (*BLUR_DETECT_KEYS, *LLM_KEYS),
            inputs=lambda c: [ws(c).source], enabled=blur_on,
            params=lambda c: {"presenter": c.presenter},
        ),
        StepDef(
            "dub", dub_step.run, ("segment",),
            ("dub", "render.pad_before", "render.pad_after", *TTS_KEYS, *LLM_KEYS),
            inputs=lambda c: [ws(c).transcript, ws(c).segments, ws(c).source], enabled=english,
        ),
        StepDef(
            "render", render_step.run, ("segment", "blur_detect", "dub"),
            ("render", "languages", "blur.enabled", "blur.style"),
            inputs=lambda c: [ws(c).transcript, ws(c).segments, ws(c).blur_manifest,
                              ws(c).dub_timeline],
            params=lambda c: {"category": c.category,
                              "output": str(render_step.output_dir(c).resolve())},
        ),
        StepDef(
            "blur_check", blur_step.run_check, ("render",),
            ("blur.categories", "blur.keep_visible", "blur.motion_fps"), enabled=blur_on,
        ),
    ]  # fmt: skip


STEP_NAMES = [s.name for s in build_steps()]


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        work_root: Path = DEFAULT_WORK_ROOT,
        output_root: Path = render_step.DEFAULT_OUTPUT_ROOT,
        cli_overrides: dict[str, Any] | None = None,
        command: str | None = None,
        progress: Reporter | None = None,
    ) -> None:
        self.settings = settings
        self.work_root = work_root
        self.output_root = output_root
        self.cli_overrides = cli_overrides
        self.command = command  # as typed, for the run log
        self.progress = progress  # live progress on the terminal (CLI); None in library use

    def stored_overrides(self, webinar_id: str) -> dict[str, Any]:
        """CLI overrides (e.g. --no-blur) saved by the last `run` of this webinar."""
        path = self.workspace(webinar_id).state
        return State.load(path).cli_overrides if path.exists() else {}

    def workspace(self, webinar_id: str) -> Workspace:
        return Workspace(self.work_root, webinar_id)

    def history(self) -> History:
        """Real rates of the steps already run on this machine (`work/stime.json`)."""
        return History(self.work_root / estimate.HISTORY_FILE)

    def estimate_video(self, video: Path) -> Forecast:
        """Forecast for a full run on `video`: reads it with ffprobe only, no API calls."""
        if not video.is_file():
            raise PipelineError(f"Video non trovato: {video}")
        source = probe(video)
        steps = estimate.enabled_steps(self.settings)
        return estimate.forecast(self.settings, source.duration, steps, history=self.history())

    def _units(
        self, ws: Workspace, video: Path, *, pills_known: bool = True,
        source: SourceInfo | None = None,
    ) -> Units:  # fmt: skip
        if source is None:
            source = SourceInfo.load(ws.source) if ws.source.exists() else probe(video)
        units = Units(video_seconds=source.duration)
        if pills_known and ws.segments.exists():
            units.pill_seconds = sum(s.duration for s in Segments.load(ws.segments).pillole)
        return units

    def run(
        self,
        video: Path | None,
        webinar_id: str,
        presenter: str | None = None,
        *,
        category: str | None = None,
        until: str | None = None,
        force: bool | Iterable[str] = False,
        from_step: str | None = None,
        only_pillola: int | None = None,
        only_lang: str | None = None,
        listeners: Iterable[RunListener] = (),
    ) -> RunOutcome:
        """Run (or resume) the pipeline.

        `video`, `presenter` and `category` default to the last run's. `only_pillola` and
        `only_lang` restrict what render re-encodes (metadata always covers every file).
        """
        ws = self.workspace(webinar_id)
        state = State.load_or_new(ws.state, webinar_id)
        video = video or (Path(state.video) if state.video else None)
        if video is None:
            raise PipelineError(
                f"Nessun video per '{webinar_id}': esegui prima `pillole run <video> "
                f"--webinar-id {webinar_id}`."
            )
        if not video.is_file():
            raise PipelineError(f"Video non trovato: {video}")
        presenter = presenter if presenter is not None else state.presenter
        category = category if category is not None else state.category

        extra = {"output_root": self.output_root, "only_pillola": only_pillola,
                 "only_lang": only_lang}  # fmt: skip
        ctx = StepContext(ws, self.settings, video=video.resolve(), presenter=presenter,
                          category=category, extra=extra)  # fmt: skip
        partial_render = only_pillola is not None or only_lang is not None
        recorder = HistoryRecorder(
            self.history(), self.settings, lambda: self._units(ws, video),
            skip=("render",) if partial_render else (),
        )  # fmt: skip
        runner = Runner(build_steps(), ctx)
        runner.state.video, runner.state.presenter = str(video.resolve()), presenter
        runner.state.category = category
        if self.cli_overrides is not None:
            runner.state.cli_overrides = self.cli_overrides
        names = set(runner.names) if force is True else set(force or ())
        todo = runner.pending(until=until, force=names, from_step=from_step)
        if not todo:
            return RunOutcome(executed=[])

        runlog = RunLog(ws, self.settings, self.command).open()
        reporter = self.progress
        runner.listener = Listeners(recorder, runlog, *([reporter] if reporter else []), *listeners)
        try:
            source = probe(video)
            runlog.set_video(source)
            fc = self._forecast(ws, video, todo, source)
            runlog.set_plan(todo, fc)
            for line in estimate.table(fc, "Stima"):
                log.info(line)
            live: AbstractContextManager[object] = nullcontext()
            if reporter is not None:
                reporter.plan(todo, fc)
                live = reporter.active()
            with live:
                executed = runner.run(until=until, force=names, from_step=from_step)
        except StepNotImplemented as exc:
            runlog.finish(OUTCOME_STOPPED, str(exc))
            return RunOutcome(executed=list(runner.executed), stopped_at=exc.step,
                              forecast=runlog.forecast, log=runlog.text_path)  # fmt: skip
        except KeyboardInterrupt:
            runlog.finish(OUTCOME_INTERRUPTED, "interrotto dall'utente (Ctrl-C)")
            raise
        except Exception as exc:
            log.debug("dettaglio dell'errore", exc_info=True)
            runlog.finish(OUTCOME_FAILED, str(exc))
            raise
        else:
            runlog.finish(OUTCOME_DONE, outputs=render_step.output_dir(ctx))
        finally:
            runlog.close()
        return RunOutcome(executed=executed, forecast=fc, log=runlog.text_path)

    def _forecast(
        self, ws: Workspace, video: Path, todo: list[str], source: SourceInfo
    ) -> Forecast:
        units = self._units(ws, video, pills_known="segment" not in todo, source=source)
        return estimate.forecast(
            self.settings, units.video_seconds, todo,
            pill_seconds=units.pill_seconds, history=self.history(),
        )  # fmt: skip

    def status(self, webinar_id: str) -> list[StepStatusView]:
        ws = self.workspace(webinar_id)
        if not ws.state.exists():
            raise PipelineError(f"Nessun workspace per '{webinar_id}' in {self.work_root}/")
        state = State.load(ws.state)
        video = Path(state.video) if state.video else None
        ctx = StepContext(
            ws, self.settings, video=video, presenter=state.presenter,
            category=state.category, extra={"output_root": self.output_root},
        )  # fmt: skip
        return Runner(build_steps(), ctx).statuses()
