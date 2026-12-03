import json
import logging
from pathlib import Path
from typing import Any

import pytest

from pillole import Pipeline, Settings
from pillole.core.runlog import RunLog
from pillole.core.steps import StepContext, StepFailed, StepResult
from pillole.core.workspace import Workspace
from pillole.segment import step as segment_step


def _logs(pipeline: Pipeline) -> tuple[str, dict[str, Any]]:
    logs = pipeline.workspace("w1").logs
    [text] = sorted(logs.glob("*.log"))
    [summary] = sorted(logs.glob("*.json"))
    return text.read_text(encoding="utf-8"), json.loads(summary.read_text(encoding="utf-8"))


def test_completed_run_leaves_text_log_and_summary(
    fake_pipeline: Pipeline, sample_video: Path, spoken_text: str
) -> None:
    outcome = fake_pipeline.run(sample_video, "w1", category="Test")
    assert outcome.log is not None and outcome.log.exists()
    text, summary = _logs(fake_pipeline)
    assert summary["outcome"] == "completato" and summary["error"] is None
    assert summary["command"] == "pillole run video.mp4 --webinar-id w1"
    assert summary["video"]["file"] == sample_video.name and summary["video"]["seconds"] == 3
    assert summary["versions"]["python"] and summary["machine"]["cpu"]
    assert summary["settings"]["providers"]["stt"] == "fake" and "fake" not in summary["settings"]
    assert summary["planned_steps"] == ["probe", "transcribe", "segment", "dub", "render"]
    assert set(summary["forecast"]["steps"]) == set(summary["planned_steps"])
    steps = summary["steps"]
    assert list(steps) == summary["planned_steps"]
    assert all(s["status"] == "done" and s["seconds"] is not None for s in steps.values())
    assert steps["transcribe"]["details"]["words"] == len(spoken_text.split())
    assert steps["segment"]["usage"]["llm_calls"] == 1
    assert steps["render"]["forecast_seconds"] is not None
    assert summary["totals"]["forecast_seconds"] == summary["forecast"]["seconds"]
    assert summary["outputs"] and summary["finished_at"] and summary["seconds"] is not None
    assert "[2/5] transcribe: completato" in text and "Consuntivo (stima → reale):" in text
    assert "Stima (video" in text
    for content in (text, json.dumps(summary)):
        assert "Giulia" not in content and "Benvenuti" not in content  # no spoken words


def test_nothing_to_do_writes_no_log(fake_pipeline: Pipeline, sample_video: Path) -> None:
    fake_pipeline.run(sample_video, "w1")
    assert fake_pipeline.run(sample_video, "w1").executed == []
    assert len(list(fake_pipeline.workspace("w1").logs.glob("*.json"))) == 1


def test_failed_step_is_recorded(
    fake_pipeline: Pipeline, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(ctx: StepContext) -> StepResult:
        raise RuntimeError("servizio non raggiungibile")

    monkeypatch.setattr(segment_step, "run", broken)
    with pytest.raises(StepFailed):
        fake_pipeline.run(sample_video, "w1")
    text, summary = _logs(fake_pipeline)
    assert summary["outcome"] == "fallito" and "servizio non raggiungibile" in summary["error"]
    assert summary["steps"]["transcribe"]["status"] == "done"
    assert summary["steps"]["segment"]["status"] == "failed"
    assert "dub" not in summary["steps"]
    assert "Traceback" in text and "RuntimeError: servizio non raggiungibile" in text


def test_interrupted_run_is_recorded(
    fake_pipeline: Pipeline, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(ctx: StepContext) -> StepResult:
        raise KeyboardInterrupt

    monkeypatch.setattr(segment_step, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        fake_pipeline.run(sample_video, "w1")
    _, summary = _logs(fake_pipeline)
    assert summary["outcome"] == "interrotto"
    assert summary["steps"]["segment"]["status"] == "running"


def test_summary_is_rewritten_while_the_run_goes(
    fake_pipeline: Pipeline, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    real = segment_step.run

    def spy(ctx: StepContext) -> StepResult:
        _, seen["summary"] = _logs(fake_pipeline)
        logging.getLogger("httpx").info("HTTP Request: POST https://example.invalid/v1 200")
        logging.getLogger("httpcore.http11").debug("send_request_headers.started")
        return real(ctx)

    monkeypatch.setattr(segment_step, "run", spy)
    fake_pipeline.run(sample_video, "w1")
    mid = seen["summary"]
    assert mid["outcome"] == "in corso"
    assert mid["steps"]["transcribe"]["status"] == "done"
    assert mid["steps"]["segment"]["status"] == "running"
    text, _ = _logs(fake_pipeline)
    assert "httpx: HTTP Request: POST https://example.invalid/v1 200" in text
    assert "send_request_headers" not in text  # library DEBUG stays out of the file


def test_runlog_names_never_collide(tmp_path: Path) -> None:
    ws = Workspace(tmp_path, "w1")
    settings = Settings.load()
    first, second = RunLog(ws, settings, None), RunLog(ws, settings, None)
    first.open().close()
    second.open().close()
    assert first.text_path != second.text_path
    assert len(list(ws.logs.glob("*.json"))) == 2
    ours = [h for h in logging.getLogger().handlers
            if str(getattr(h, "baseFilename", "")).startswith(str(tmp_path))]  # fmt: skip
    assert ours == []


def test_url_secrets_are_masked_in_the_file(tmp_path: Path) -> None:
    ws = Workspace(tmp_path, "w1")
    runlog = RunLog(ws, Settings.load(), None).open()
    try:
        logging.getLogger("httpx").info(
            'HTTP Request: %s %s "%s"', "POST",
            "https://example.invalid/upload/v1beta/files?upload_id=AbC123-xyz&x=1", "200 OK",
        )  # fmt: skip
    finally:
        runlog.close()
    text = runlog.text_path.read_text(encoding="utf-8")
    assert "upload_id=***&x=1" in text and "AbC123" not in text
