"""Checkpoint D (offline): synthetic webinar → IT and dubbed EN pills, metadata, rerun no-op."""

import json
import subprocess
from pathlib import Path

import pytest
from make_fixture_video import make_fixture
from typer.testing import CliRunner

from pillole.cli import app
from pillole.core.protocols import Transcription, Word
from pillole.dub.timing import Timeline
from pillole.transcribe.normalize import build_transcript

FPS = 10


def _segment(a: int, b: int, type_: str, title: str) -> dict[str, object]:
    return {"start_sentence_id": a, "end_sentence_id": b, "type": type_, "title_it": title,
            "title_en": f"{title} EN", "description_it": "Descrizione.", "description_en": "About.",
            "tags_it": ["a", "b", "c"], "tags_en": ["a", "b", "c"]}  # fmt: skip


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("cpD")
    fx = make_fixture(root / "fx", duration=150, fps=FPS)
    words = json.loads(fx["stt"].read_text())
    sentences = build_transcript(Transcription(
        provider="fake", language="it", duration=words["duration"],
        words=[Word.model_validate(w) for w in words["words"]])).sentences  # fmt: skip
    starts = [s.start for s in sentences]
    a = max(i for i, t in enumerate(starts) if t < 6)
    b = max(i for i, t in enumerate(starts) if t < 80)
    last = len(sentences) - 1
    segments = {"segments": [_segment(0, a, "intro", "Benvenuto"),
                             _segment(a + 1, b, "tutorial", "Gestire le prenotazioni"),
                             _segment(b + 1, last, "concetti", "Tariffe e revenue")]}  # fmt: skip

    def english(lo: int, hi: int) -> dict[str, object]:
        return {"sentences": [{"id": s.id, "text_en": f"English sentence number {s.id} here."}
                              for s in sentences[lo : hi + 1]]}  # fmt: skip

    (root / "llm.json").write_text(json.dumps([segments, english(a + 1, b), english(b + 1, last)]))
    (root / "config.yaml").write_text(
        "providers: {stt: fake, llm: fake, tts: fake}\n"
        f"fake: {{transcript: {fx['stt']}, llm_responses: llm.json, tts_seconds_per_word: 0.5}}\n"
        "render: {preset: ultrafast}\n",
        encoding="utf-8",
    )
    return root


def _durations(path: Path) -> dict[str, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                          "-of", "json", str(path)], capture_output=True, text=True,
                         check=True).stdout  # fmt: skip
    return {s["codec_type"]: float(s["duration"]) for s in json.loads(out)["streams"]}


def test_it_and_en_pills(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["run", "fx/video.mp4", "--webinar-id", "demo", "--no-blur",
                                      "--langs", "it,en", "--category", "RM"])  # fmt: skip
    assert result.exit_code == 0, result.output
    out = project / "output" / "demo"
    assert sorted(p.name for p in out.glob("*.mp4")) == [
        "01_gestire-le-prenotazioni_en.mp4", "01_gestire-le-prenotazioni_it.mp4",
        "02_tariffe-e-revenue_en.mp4", "02_tariffe-e-revenue_it.mp4",
    ]  # fmt: skip
    timeline = Timeline.load(project / "work" / "demo" / "dub" / "timeline.json")
    assert any(p.total_freeze > 0 for p in timeline.pills)  # the fake voice is slower than IT
    meta = json.loads((out / "metadata.json").read_text())["pillole"]
    assert [(m["pillola"], m["lang"]) for m in meta] == [(1, "it"), (1, "en"), (2, "it"),
                                                          (2, "en")]  # fmt: skip
    for pill in timeline.pills:
        it = next(m for m in meta if m["pillola"] == pill.pillola and m["lang"] == "it")
        en = next(m for m in meta if m["pillola"] == pill.pillola and m["lang"] == "en")
        assert en["title"].endswith(" EN")
        d_it, d_en = _durations(out / it["file"]), _durations(out / en["file"])
        assert d_en["video"] == pytest.approx(d_it["video"] + pill.total_freeze, abs=2 / FPS)
        assert d_en["audio"] == pytest.approx(d_en["video"], abs=2 / FPS)
        for item in pill.items:
            assert 1.0 <= item.stretch <= 1.15 + 1e-6


def test_rerun_is_a_no_op(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)
    out = project / "output" / "demo"
    before = {p.name: p.stat().st_mtime_ns for p in out.glob("*.mp4")}
    again = CliRunner().invoke(app, ["run", "fx/video.mp4", "--webinar-id", "demo"])
    assert again.exit_code == 0 and "Niente da fare" in again.output
    assert {p.name: p.stat().st_mtime_ns for p in out.glob("*.mp4")} == before
