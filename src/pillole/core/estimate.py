"""Time and cost forecast per step, calibrated by the runs already done on this machine.

Each step has a work unit (video minutes, pill minutes, output minutes). Time and API usage are
`fixed + rate × units`; cost is usage × the prices in config (`prezzi:`). Starting figures were
measured on 4 cores in December 2026 (a 1.8-minute clip and a 26-minute webinar) and are rough.
Every completed step appends its real time and usage to `work/stime.json`; the forecast then
scales the default by the median of actual / default over the last runs of the same kind.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pillole.core.artifacts import atomic_write_json
from pillole.core.config import Settings
from pillole.core.state import StepRecord
from pillole.core.steps import RunListener

HISTORY_FILE = "stime.json"
HISTORY_VERSION = 1
HISTORY_KEEP = 200
HISTORY_WINDOW = 10
MIN_UNITS = 0.5  # runs on less than half a minute say little about rates
PILL_SHARE = 0.6  # pill minutes / video minutes, measured on the first real webinar


@dataclass(frozen=True)
class Model:
    unit: str  # video | pill | output
    fixed_seconds: float
    seconds_per_unit: float
    fixed_usage: dict[str, float] = field(default_factory=dict)
    usage_per_unit: dict[str, float] = field(default_factory=dict)


DEFAULTS: dict[str, Model] = {
    "probe": Model("video", 1, 0),
    "transcribe": Model("video", 5, 2.0, usage_per_unit={"stt_audio_seconds": 60}),
    "segment": Model("video", 24, 1.4, {"llm_input_tokens": 300, "llm_output_tokens": 1500},
                     {"llm_input_tokens": 420, "llm_output_tokens": 170}),
    "blur_detect": Model("video", 10, 90, usage_per_unit={"llm_input_tokens": 1500,
                                                          "llm_output_tokens": 600}),
    "dub": Model("pill", 10, 16, usage_per_unit={"llm_input_tokens": 700, "llm_output_tokens": 1500,
                                                 "tts_output_tokens": 1200}),
    "render": Model("output", 5, 12),
    "blur_check": Model("output", 5, 85, usage_per_unit={"llm_input_tokens": 300,
                                                         "llm_output_tokens": 150}),
}  # fmt: skip


@dataclass(frozen=True)
class StepEstimate:
    name: str
    units: float
    seconds: float
    usage: dict[str, float]
    cost_usd: float
    basis: str  # "predefinito" or "storico (N run)"


@dataclass(frozen=True)
class Forecast:
    video_minutes: float
    pill_minutes: float
    pill_minutes_known: bool
    steps: list[StepEstimate]

    @property
    def seconds(self) -> float:
        return sum(s.seconds for s in self.steps)

    @property
    def cost_usd(self) -> float:
        return sum(s.cost_usd for s in self.steps)

    def step(self, name: str) -> StepEstimate | None:
        return next((s for s in self.steps if s.name == name), None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "video_minutes": round(self.video_minutes, 2),
            "pill_minutes": round(self.pill_minutes, 2),
            "pill_minutes_known": self.pill_minutes_known,
            "seconds": round(self.seconds),
            "cost_usd": round(self.cost_usd, 4),
            "steps": {s.name: {"units": round(s.units, 2), "seconds": round(s.seconds),
                               "cost_usd": round(s.cost_usd, 4), "basis": s.basis,
                               "usage": {k: round(v) for k, v in s.usage.items()}}
                      for s in self.steps},
        }  # fmt: skip


def history_key(step: str, settings: Settings) -> str:
    """Runs are comparable only with the same providers and models doing the work."""
    p, g = settings.providers, settings.gemini
    llm = f"{p.llm}:{g.llm_model}"
    return {
        "transcribe": f"{p.stt}:{g.stt_model if p.stt == 'gemini' else ''}",
        "segment": llm,
        "blur_detect": f"{settings.blur.ocr_engine}+{p.pii}+{llm}",
        "dub": f"{llm}+{p.tts}:{g.tts_model if p.tts == 'gemini' else ''}",
        "blur_check": f"{settings.blur.ocr_engine}+{p.pii}+{llm}",
    }.get(step, step)


def cost_of(step: str, usage: dict[str, float], settings: Settings) -> float:
    """Price a usage dict with the prices in config, for the providers that do the work."""
    prices, p = settings.prezzi, settings.providers
    stt_hour = {"gemini": prices.gemini.stt_per_ora_audio, "azure": prices.azure.stt_per_ora_audio,
                "elevenlabs": prices.elevenlabs.stt_per_ora_audio}.get(p.stt, 0.0)  # fmt: skip
    gemini_llm = p.llm == "gemini"
    cost = usage.get("stt_audio_seconds", 0) / 3600 * stt_hour
    if gemini_llm:
        cost += usage.get("llm_input_tokens", 0) * prices.gemini.llm_input_per_mtoken / 1e6
        cost += usage.get("llm_output_tokens", 0) * prices.gemini.llm_output_per_mtoken / 1e6
    if p.tts == "gemini":
        cost += usage.get("tts_output_tokens", 0) * prices.gemini.tts_output_per_mtoken / 1e6
    return cost


class History:
    """`work/stime.json`: real rates of completed steps on this machine."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[dict[str, Any]] = []
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("version") == HISTORY_VERSION:
                    self.entries = list(data.get("entries", []))
            except (OSError, ValueError):
                self.entries = []

    def add(self, step: str, key: str, units: float, seconds: float,
            usage: dict[str, float]) -> None:  # fmt: skip
        if units < MIN_UNITS or step not in DEFAULTS:
            return
        self.entries.append({"step": step, "key": key, "units": round(units, 3),
                             "seconds": round(seconds, 2),
                             "usage": {k: v for k, v in usage.items() if k != "cost_usd"},
                             "at": datetime.now(UTC).isoformat(timespec="seconds")})  # fmt: skip
        self.entries = self.entries[-HISTORY_KEEP:]
        atomic_write_json(self.path, {"version": HISTORY_VERSION, "entries": self.entries})

    def recent(self, step: str, key: str) -> list[dict[str, Any]]:
        same = [e for e in self.entries if e["step"] == step and e["key"] == key]
        return same[-HISTORY_WINDOW:]


def _base(model: Model, units: float) -> tuple[float, dict[str, float]]:
    """Default time and usage for `units` of work, before any calibration."""
    keys = set(model.fixed_usage) | set(model.usage_per_unit)
    usage = {k: model.fixed_usage.get(k, 0.0) + model.usage_per_unit.get(k, 0.0) * units
             for k in keys}  # fmt: skip
    return model.fixed_seconds + model.seconds_per_unit * units, usage


def _factor(pairs: list[tuple[float, float]]) -> float | None:
    """Median of actual / default over past runs (pairs with a positive default only)."""
    ratios = [actual / base for actual, base in pairs if base > 0]
    return statistics.median(ratios) if ratios else None


def _estimate_step(name: str, units: float, history: History | None,
                   settings: Settings) -> StepEstimate:  # fmt: skip
    """Default model scaled by how past runs of the same kind compared with it.

    A correction factor (not a refitted rate) keeps the fixed part meaningful: one short clip
    shrinks the whole estimate instead of leaving a fixed cost larger than the run itself.
    """
    model = DEFAULTS[name]
    seconds, usage = _base(model, units)
    runs = history.recent(name, history_key(name, settings)) if history else []
    basis = "predefinito"
    if runs:
        past = [(e, *_base(model, e["units"])) for e in runs]
        factor = _factor([(e["seconds"], base_s) for e, base_s, _ in past])
        seconds = seconds * factor if factor is not None else seconds
        for key in {k for e in runs for k in e["usage"]} | set(usage):
            k_factor = _factor([(e["usage"].get(key, 0.0), base_u.get(key, 0.0))
                                for e, _, base_u in past])  # fmt: skip
            if k_factor is not None:
                usage[key] = usage.get(key, 0.0) * k_factor
            else:  # usage the default model does not know about: rate per unit
                usage[key] = statistics.median(e["usage"].get(key, 0.0) / e["units"]
                                               for e in runs) * units  # fmt: skip
        basis = f"storico ({len(runs)} run)"
    return StepEstimate(name=name, units=units, seconds=seconds, usage=usage,
                        cost_usd=cost_of(name, usage, settings), basis=basis)  # fmt: skip


def units_for(name: str, settings: Settings, video_minutes: float, pill_minutes: float) -> float:
    unit = DEFAULTS[name].unit
    if unit == "video":
        return video_minutes
    if unit == "pill":
        return pill_minutes
    return pill_minutes * len(settings.languages)


def forecast(
    settings: Settings,
    video_seconds: float,
    steps: list[str],
    *,
    pill_seconds: float | None = None,
    history: History | None = None,
) -> Forecast:
    """Forecast for `steps` (the ones still to run, in order)."""
    video_minutes = video_seconds / 60
    known = pill_seconds is not None
    pill_minutes = (pill_seconds / 60) if pill_seconds is not None else video_minutes * PILL_SHARE
    estimates = [
        _estimate_step(name, units_for(name, settings, video_minutes, pill_minutes), history,
                       settings)
        for name in steps if name in DEFAULTS
    ]  # fmt: skip
    return Forecast(video_minutes, pill_minutes, known, estimates)


@dataclass
class Units:
    """Work units of a webinar, as far as they are known (pill seconds only after segment)."""

    video_seconds: float
    pill_seconds: float | None = None


class HistoryRecorder(RunListener):
    """Appends each completed step's real rates to the history, for the next forecasts."""

    def __init__(self, history: History, settings: Settings, units: Callable[[], Units],
                 skip: Iterable[str] = ()) -> None:  # fmt: skip
        self._history, self._settings, self._units = history, settings, units
        self._skip = set(skip)

    def step_finished(self, name: str, record: StepRecord) -> None:
        if name not in DEFAULTS or name in self._skip or record.duration_seconds is None:
            return
        try:
            known = self._units()
        except (OSError, ValueError):
            return  # artifacts unreadable: no calibration point, never a failed run
        pill = known.pill_seconds if known.pill_seconds is not None else 0.0
        units = units_for(name, self._settings, known.video_seconds / 60, pill / 60)
        if name == "render" and "output_minutes" in record.details:
            units = float(record.details["output_minutes"])
        self._history.add(name, history_key(name, self._settings), units,
                          record.duration_seconds, record.usage)  # fmt: skip


def enabled_steps(settings: Settings) -> list[str]:
    steps = ["probe", "transcribe", "segment"]
    if settings.blur.enabled:
        steps.append("blur_detect")
    if "en" in settings.languages:
        steps.append("dub")
    steps.append("render")
    if settings.blur.enabled:
        steps.append("blur_check")
    return steps


def clock(seconds: float) -> str:
    seconds = max(0, round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def _row(name: str, seconds: float, cost: float, basis: str) -> str:
    time, money = "~" + clock(seconds), "$" + format(cost, ".2f")
    return f"  {name:<12} {time:>9} {money:>8}  {basis}".rstrip()


def table(fc: Forecast, title: str) -> list[str]:
    pills = (f"pillole {clock(fc.pill_minutes * 60)}" if fc.pill_minutes_known
             else f"pillole ~{clock(fc.pill_minutes * 60)} stimate")  # fmt: skip
    lines = [f"{title} (video {clock(fc.video_minutes * 60)}, {pills}):",
             f"  {'STEP':<12} {'TEMPO':>9} {'COSTO':>8}  BASE"]  # fmt: skip
    for s in fc.steps:
        lines.append(_row(s.name, s.seconds, s.cost_usd, s.basis))
    lines.append(_row("TOTALE", fc.seconds, fc.cost_usd, ""))
    return lines
