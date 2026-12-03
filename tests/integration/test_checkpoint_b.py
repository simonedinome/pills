"""Checkpoint B: offline end-to-end run on the synthetic webinar → IT pills + metadata."""

import csv
import json
import subprocess
from pathlib import Path

import pytest
from make_fixture_video import make_fixture
from typer.testing import CliRunner

from pillole.cli import app
from pillole.core.protocols import Transcription, Word
from pillole.transcribe.normalize import build_transcript

FPS = 10


def _segment(a: int, b: int, type_: str, title: str) -> dict[str, object]:
    return {
        "start_sentence_id": a, "end_sentence_id": b, "type": type_,
        "title_it": title, "title_en": f"{title} (EN)",
        "description_it": f"Descrizione di {title}.", "description_en": f"About {title}.",
        "tags_it": ["hotel", "gestionale", "prenotazioni"],
        "tags_en": ["hotel", "pms", "bookings"],
    }  # fmt: skip


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("cpB")
    fx = make_fixture(root / "fx", duration=150, fps=FPS)
    words = json.loads(fx["stt"].read_text())
    transcript = build_transcript(Transcription(
        provider="fake", language="it", duration=words["duration"],
        words=[Word.model_validate(w) for w in words["words"]],
    ))  # fmt: skip
    starts = [s.start for s in transcript.sentences]
    a = max(i for i, t in enumerate(starts) if t < 6)
    b = max(i for i, t in enumerate(starts) if t < 80)
    last = len(starts) - 1
    answer = {"segments": [_segment(0, a, "intro", "Benvenuto"),
                           _segment(a + 1, b, "tutorial", "Gestire le prenotazioni"),
                           _segment(b + 1, last, "concetti", "Tariffe e revenue")]}  # fmt: skip
    (root / "llm.json").write_text(json.dumps([answer]))
    (root / "config.yaml").write_text(
        "providers: {stt: fake, llm: fake}\n"
        f"fake: {{transcript: {fx['stt']}, llm_responses: llm.json}}\n"
        "render: {preset: ultrafast}\n",
        encoding="utf-8",
    )
    return root


def _probe(path: Path) -> dict[str, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                          "-of", "json", str(path)], capture_output=True, text=True,
                         check=True).stdout  # fmt: skip
    return {s["codec_type"]: float(s["duration"]) for s in json.loads(out)["streams"]}


def test_run_produces_it_pills_and_metadata(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, [
        "run", "fx/video.mp4", "--webinar-id", "demo", "--no-blur", "--langs", "it",
        "--category", "Revenue Management", "--presenter", "Anna Bianchi",
    ])  # fmt: skip
    assert result.exit_code == 0, result.output
    out = project / "output" / "demo"
    files = sorted(p.name for p in out.glob("*.mp4"))
    assert files == ["01_gestire-le-prenotazioni_it.mp4", "02_tariffe-e-revenue_it.mp4"]

    meta = json.loads((out / "metadata.json").read_text())["pillole"]
    assert [m["pillola"] for m in meta] == [1, 2]
    for m in meta:
        streams = _probe(out / m["file"])
        expected = m["source_end"] - m["source_start"]
        assert 60 <= m["duration"] <= 900
        assert streams["video"] == pytest.approx(expected, abs=1 / FPS + 0.01)
        assert streams["audio"] == pytest.approx(streams["video"], abs=1 / FPS + 0.03)
        assert m["category"] == "Revenue Management" and m["blur_enabled"] is False
        assert m["lang"] == "it" and m["type"] in ("tutorial", "concetti")

    rows = list(csv.DictReader((out / "metadata.csv").open()))
    assert len(rows) == 2 and rows[0]["tags"] == "hotel;gestionale;prenotazioni"
    assert rows[0]["blur_enabled"] == "false"


def test_rerun_is_a_no_op_and_single_pill_rerender(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project)
    out = project / "output" / "demo"
    before = {p.name: p.stat().st_mtime_ns for p in out.glob("*.mp4")}
    again = CliRunner().invoke(app, ["run", "fx/video.mp4", "--webinar-id", "demo", "--no-blur",
                                     "--langs", "it"])  # fmt: skip
    assert again.exit_code == 0 and "Niente da fare" in again.output
    assert {p.name: p.stat().st_mtime_ns for p in out.glob("*.mp4")} == before

    status = CliRunner().invoke(app, ["status", "demo"])  # saved --no-blur --langs it apply
    assert "da rifare" not in status.output, status.output
    one = CliRunner().invoke(app, ["render", "demo", "--pillola", "2"])
    assert one.exit_code == 0, one.output
    after = {p.name: p.stat().st_mtime_ns for p in out.glob("*.mp4")}
    assert after["01_gestire-le-prenotazioni_it.mp4"] == before["01_gestire-le-prenotazioni_it.mp4"]
    assert after["02_tariffe-e-revenue_it.mp4"] != before["02_tariffe-e-revenue_it.mp4"]
    assert len(json.loads((out / "metadata.json").read_text())["pillole"]) == 2
