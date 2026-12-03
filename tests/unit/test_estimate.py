import json
from pathlib import Path

import pytest

from pillole.core import estimate
from pillole.core.config import Settings
from pillole.core.estimate import History, HistoryRecorder, Units, forecast, history_key, table
from pillole.core.state import StepRecord

GEMINI = {"providers": {"stt": "gemini", "llm": "gemini", "tts": "gemini"}}
STEPS = ["probe", "transcribe", "segment", "dub", "render"]


def _settings(**extra: object) -> Settings:
    return Settings.load(overrides={**GEMINI, "languages": ["it", "en"], **extra})


def test_default_forecast_is_deterministic() -> None:
    fc = forecast(_settings(), 600, STEPS)
    assert not fc.pill_minutes_known and fc.pill_minutes == pytest.approx(6.0)
    transcribe, dub, render = fc.step("transcribe"), fc.step("dub"), fc.step("render")
    assert transcribe is not None and dub is not None and render is not None
    assert transcribe.seconds == pytest.approx(5 + 2.0 * 10)
    assert transcribe.cost_usd == pytest.approx(600 / 3600 * 0.50)
    assert dub.units == pytest.approx(6.0) and dub.seconds == pytest.approx(10 + 16 * 6)
    assert render.units == pytest.approx(12.0)  # pills × 2 languages
    assert all(s.basis == "predefinito" for s in fc.steps)
    assert fc.seconds == pytest.approx(sum(s.seconds for s in fc.steps))
    assert forecast(_settings(), 600, STEPS).as_dict() == fc.as_dict()


def test_known_pill_minutes_and_languages_drive_later_steps() -> None:
    fc = forecast(_settings(languages=["it"]), 600, ["render"], pill_seconds=240)
    assert fc.pill_minutes_known
    render = fc.step("render")
    assert render is not None and render.units == pytest.approx(4.0)


def test_prices_in_config_change_the_cost() -> None:
    base = forecast(_settings(), 600, ["segment"]).cost_usd
    doubled = _settings(prezzi={"gemini": {"llm_input_per_mtoken": 0.60,
                                           "llm_output_per_mtoken": 5.0}})  # fmt: skip
    assert forecast(doubled, 600, ["segment"]).cost_usd == pytest.approx(2 * base)
    free = _settings(prezzi={"gemini": {"stt_per_ora_audio": 0}})
    assert forecast(free, 600, ["transcribe"]).cost_usd == 0


def test_cost_follows_the_configured_stt_provider() -> None:
    azure = Settings.load(overrides={"providers": {"stt": "azure"}})
    eleven = Settings.load(overrides={"providers": {"stt": "elevenlabs"}})
    usage = {"stt_audio_seconds": 3600.0}
    assert estimate.cost_of("transcribe", usage, azure) == pytest.approx(1.0)
    assert estimate.cost_of("transcribe", usage, eleven) == pytest.approx(0.40)


def test_history_scales_the_default_by_the_median_factor(tmp_path: Path) -> None:
    settings = _settings()
    history = History(tmp_path / "stime.json")
    key = history_key("transcribe", settings)
    for seconds in (25, 45, 1005):  # 1×, 1.8× and 40× the default of 5 + 2 × 10 = 25 s
        usage = {"stt_audio_seconds": 600, "cost_usd": 1, "stt_calls": 2}
        history.add("transcribe", key, 10, seconds, usage)
    history.add("transcribe", "azure:", 10, 5000, {})  # another provider: ignored
    fc = forecast(settings, 1200, ["transcribe"], history=History(history.path))
    step = fc.step("transcribe")
    assert step is not None and step.basis == "storico (3 run)"
    assert step.seconds == pytest.approx((5 + 2 * 20) * 1.8)  # median factor, not the mean
    assert step.usage["stt_audio_seconds"] == pytest.approx(1200)
    assert step.usage["stt_calls"] == pytest.approx(4)  # not in the default model: per unit
    saved = json.loads(history.path.read_text())
    assert saved["version"] == 1 and "cost_usd" not in saved["entries"][0]["usage"]


def test_history_keeps_recent_runs_and_ignores_tiny_ones(tmp_path: Path) -> None:
    history = History(tmp_path / "stime.json")
    history.add("segment", "k", 0.1, 50, {})  # a 6 s clip says nothing about rates
    history.add("unknown", "k", 10, 50, {})
    assert history.entries == []
    for i in range(estimate.HISTORY_WINDOW + 5):
        history.add("segment", "k", 10, 45 + i, {})
    assert [e["seconds"] for e in history.recent("segment", "k")][0] == 50


def test_corrupt_history_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "stime.json"
    path.write_text("{not json")
    assert History(path).entries == []


def test_recorder_uses_real_units(tmp_path: Path) -> None:
    settings = _settings()
    history = History(tmp_path / "stime.json")
    units = Units(video_seconds=1200, pill_seconds=480)
    recorder = HistoryRecorder(history, settings, lambda: units, skip=("blur_check",))
    rec = StepRecord(status="done", duration_seconds=100.0, usage={"tts_output_tokens": 10})
    recorder.step_finished("dub", rec)
    recorder.step_finished("render", StepRecord(status="done", duration_seconds=60.0,
                                                details={"output_minutes": 15.5}))  # fmt: skip
    recorder.step_finished("blur_check", rec)
    recorder.step_finished("probe", StepRecord(status="done"))  # no duration: ignored
    assert [(e["step"], e["units"]) for e in history.entries] == [("dub", 8.0), ("render", 15.5)]


def test_recorder_never_breaks_a_run(tmp_path: Path) -> None:
    def broken() -> Units:
        raise ValueError("segments.json illeggibile")

    history = History(tmp_path / "stime.json")
    HistoryRecorder(history, _settings(), broken).step_finished(
        "segment", StepRecord(status="done", duration_seconds=5.0)
    )
    assert history.entries == []


def test_table_lists_steps_and_total() -> None:
    lines = table(forecast(_settings(), 1590, STEPS), "Stima test")
    assert lines[0] == "Stima test (video 26 min, pillole ~16 min stimate):"
    assert lines[1].split() == ["STEP", "TEMPO", "COSTO", "BASE"]
    assert lines[-1].split()[0] == "TOTALE"
    assert [line.split()[0] for line in lines[2:-1]] == STEPS


@pytest.mark.parametrize(
    ("seconds", "text"), [(0, "0 s"), (59.4, "59 s"), (90, "2 min"), (3600, "1 h 00 min")]
)
def test_clock(seconds: float, text: str) -> None:
    assert estimate.clock(seconds) == text


def test_enabled_steps_follow_settings() -> None:
    assert estimate.enabled_steps(_settings(blur={"enabled": False}, languages=["it"])) == [
        "probe", "transcribe", "segment", "render",
    ]  # fmt: skip
    assert "blur_check" in estimate.enabled_steps(_settings())


def test_one_short_run_shrinks_the_fixed_part_too(tmp_path: Path) -> None:
    settings = _settings()
    history = History(tmp_path / "stime.json")
    default = forecast(settings, 108, ["segment"]).step("segment")
    assert default is not None
    history.add("segment", history_key("segment", settings), 1.8, default.seconds / 2, {})
    step = forecast(settings, 108, ["segment"], history=history).step("segment")
    assert step is not None and step.seconds == pytest.approx(default.seconds / 2)
