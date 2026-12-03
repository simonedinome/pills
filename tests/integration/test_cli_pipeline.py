import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pillole import Pipeline, Settings
from pillole.cli import app
from pillole.core.state import State

runner = CliRunner()
ALTRO = {
    "start_sentence_id": 0, "end_sentence_id": 0, "type": "altro",
    "title_it": "Saluti", "title_en": "Greetings",
    "description_it": "Saluto iniziale.", "description_en": "Opening greeting.",
    "tags_it": ["saluti", "inizio", "webinar"], "tags_en": ["greetings", "start", "webinar"],
}  # fmt: skip


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run in a temp dir whose config.yaml selects the offline `fake` STT provider."""
    monkeypatch.chdir(tmp_path)
    words = {"duration": 3, "words": [{"text": "Ciao.", "start": 0.1, "end": 0.5}]}
    (tmp_path / "stt.json").write_text(json.dumps(words))
    (tmp_path / "llm.json").write_text(json.dumps([{"segments": [ALTRO]}]))
    (tmp_path / "config.yaml").write_text(
        "providers: {stt: fake, llm: fake, pii: fake}\n"
        "fake: {transcript: stt.json, llm_responses: llm.json}\n",
        encoding="utf-8",
    )


def test_run_completes_every_step(sample_video: Path) -> None:
    result = runner.invoke(
        app, ["run", str(sample_video), "--webinar-id", "w1", "--presenter", "Anna Bianchi"]
    )
    assert result.exit_code == 0, result.output
    assert "Traceback" not in result.output
    assert ("Step eseguiti: probe, transcribe, segment, blur_detect, dub, render, blur_check"
            in result.output)  # fmt: skip
    state = State.load(Path("work/w1/state.json"))
    assert all(r.status == "done" for r in state.steps.values())
    assert Path("work/w1/blur/manifest.json").exists() and Path("work/w1/blur/ocr.jsonl").exists()
    assert Path("work/w1/dub/timeline.json").exists()  # no pill to dub: empty timeline
    assert state.presenter == "Anna Bianchi"
    assert Path("work/w1/source.json").exists()

    again = runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w1"])
    assert again.exit_code == 0
    assert "Niente da fare" in again.output  # everything skipped on resume


def test_status_table(sample_video: Path) -> None:
    runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w1"])
    result = runner.invoke(app, ["status", "w1"])
    assert result.exit_code == 0, result.output
    lines = {line.split()[0]: line for line in result.output.splitlines()[1:]}
    assert "completato" in lines["probe"]
    assert "completato" in lines["blur_detect"]
    assert "completato" in lines["dub"]
    assert "TOTALE" in lines


def test_status_flags_stale_steps_after_source_change(sample_video: Path, tmp_path: Path) -> None:
    video = tmp_path / "copy.mp4"
    video.write_bytes(sample_video.read_bytes())
    runner.invoke(app, ["run", str(video), "--webinar-id", "w1"])
    video.write_bytes(video.read_bytes() + b"\0")
    assert "da rifare" in runner.invoke(app, ["status", "w1"]).output


def test_status_unknown_webinar() -> None:
    result = runner.invoke(app, ["status", "nope"])
    assert result.exit_code == 1
    assert "Nessun workspace" in result.output


def test_step_command_reuses_stored_video(sample_video: Path) -> None:
    runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w1"])
    assert runner.invoke(app, ["transcribe", "w1"]).exit_code == 0  # already done
    forced = runner.invoke(app, ["transcribe", "w1", "--force"])
    assert "Step eseguiti: transcribe" in forced.output
    assert runner.invoke(app, ["segment", "w1"]).exit_code == 0  # already done
    assert runner.invoke(app, ["blur", "detect", "w1"]).exit_code == 0  # already done
    assert runner.invoke(app, ["dub", "w1"]).exit_code == 0  # already done


def test_step_command_without_prior_run() -> None:
    result = runner.invoke(app, ["segment", "w9"])
    assert result.exit_code == 1
    assert "pillole run" in result.output


def test_no_blur_and_langs_mark_steps_skipped(sample_video: Path) -> None:
    pipeline = Pipeline(Settings.load(overrides={"blur": {"enabled": False}, "languages": ["it"]}))
    outcome = pipeline.run(sample_video, "w2")
    assert outcome.stopped_at is None  # blur_detect, dub and blur_check are skipped
    statuses = {v.name: v.record.status for v in pipeline.status("w2")}
    assert statuses["blur_detect"] == statuses["dub"] == statuses["blur_check"] == "skipped"
    assert statuses["render"] == "done"
    assert Path("output/w2/metadata.json").exists()  # no exportable segment: empty metadata
    statuses = {v.name: v.record.status for v in pipeline.status("w2")}
    assert statuses["probe"] == "done"


@pytest.mark.parametrize(
    "args",
    [
        ["run", "missing.mp4", "--webinar-id", "w1"],
        ["run", "x.mp4", "--webinar-id", "../evil"],
        ["run", "x.mp4", "--webinar-id", "w1", "--from-step", "bogus"],
        ["blur", "add", "w1", "--box", "1,2,3", "--from", "0", "--to", "1"],
        ["blur", "add", "w1", "--text", "Mario", "--from", "1:99"],
        ["blur", "add", "w1"],
    ],
)
def test_bad_input_fails_without_traceback(args: list[str]) -> None:
    Path("x.mp4").write_bytes(b"x")
    result = runner.invoke(app, args)
    assert result.exit_code != 0
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_invalid_config_is_reported(tmp_path: Path) -> None:
    cfg = tmp_path / "bad.yaml"
    cfg.write_text("gemini: {api_key: leaked}\n")
    result = runner.invoke(app, ["status", "w1", "--config", str(cfg)])
    assert result.exit_code == 1
    assert "segrete" in result.output


def test_blur_check_before_any_run_fails_clearly() -> None:
    result = runner.invoke(app, ["blur", "check", "w9"])
    assert result.exit_code == 1 and "pillole run" in result.output


def test_blur_flag_overrides_a_saved_no_blur(sample_video: Path) -> None:
    runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w3", "--no-blur", "--langs",
                        "it"])  # fmt: skip
    assert State.load(Path("work/w3/state.json")).cli_overrides["blur"] == {"enabled": False}
    runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w3", "--blur"])
    state = State.load(Path("work/w3/state.json"))
    assert state.cli_overrides["blur"] == {"enabled": True}
    assert state.cli_overrides["languages"] == ["it"]  # untouched flags stay saved


def test_status_tells_running_from_interrupted(sample_video: Path) -> None:
    import os
    import socket

    from pillole.core.state import utcnow

    runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w4"])
    path = Path("work/w4/state.json")
    state = State.load(path)
    rec = state.steps["dub"]
    rec.status, rec.pid, rec.host, rec.started_at = (
        "running",
        os.getpid(),
        socket.gethostname(),
        utcnow(),
    )
    state.save(path)
    live = runner.invoke(app, ["status", "w4"]).output
    assert "in corso" in live and "Elaborazione in corso" in live
    rec.pid = 2**22 + 12345  # no such process
    state.save(path)
    dead = runner.invoke(app, ["status", "w4"]).output
    assert "interrotto" in dead and "Elaborazione in corso" not in dead


def test_stima_reads_only_the_video(sample_video: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pillole.core import registry

    def boom(*_: object, **__: object) -> None:
        raise AssertionError("pillole stima non deve chiamare alcun provider")

    for name in ("create", "transcriber", "synthesizer", "llm", "pii_classifier"):
        monkeypatch.setattr(registry, name, boom)
    result = runner.invoke(app, ["stima", str(sample_video), "--no-blur", "--langs", "it,en"])
    assert result.exit_code == 0, result.output
    rows = [line.split()[0] for line in result.output.splitlines()]
    assert {"transcribe", "segment", "dub", "render", "TOTALE"} <= set(rows)
    assert "blur_detect" not in rows
    assert not Path("work").exists()


def test_stima_missing_video() -> None:
    result = runner.invoke(app, ["stima", "nope.mp4"])
    assert result.exit_code == 1
    assert "Video non trovato" in result.output


def test_run_logs_the_forecast_and_records_history(
    sample_video: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from pillole.core import estimate

    monkeypatch.setattr(estimate, "MIN_UNITS", 0.0)
    caplog.set_level("INFO")
    result = runner.invoke(app, ["run", str(sample_video), "--webinar-id", "w1", "--no-blur"])
    assert result.exit_code == 0, result.output
    assert any(r.getMessage().startswith("Stima (video") for r in caplog.records)
    entries = json.loads(Path("work/stime.json").read_text())["entries"]
    assert [e["step"] for e in entries] == ["probe", "transcribe", "segment", "dub", "render"]
