import json
from pathlib import Path

import pytest

from pillole import Pipeline, Settings
from pillole.core.state import State
from pillole.core.steps import StepFailed
from pillole.transcribe.audio import AudioError, audio_duration, extract_audio, slice_audio
from pillole.transcribe.model import Transcript

WORDS = {
    "duration": 3.0,
    "words": [
        {"text": "Buongiorno", "start": 0.1, "end": 0.6},
        {"text": "a", "start": 0.65, "end": 0.7},
        {"text": "tutti.", "start": 0.75, "end": 1.1},
        {"text": "Iniziamo", "start": 1.5, "end": 2.0},
    ],
}


SEGMENTS = {"segments": [{
    "start_sentence_id": 0, "end_sentence_id": 1, "type": "intro",
    "title_it": "Apertura", "title_en": "Opening",
    "description_it": "Saluti e avvio.", "description_en": "Greetings and start.",
    "tags_it": ["saluti", "avvio", "intro"], "tags_en": ["greetings", "start", "intro"],
}]}  # fmt: skip


def _settings(tmp_path: Path, words: dict[str, object]) -> Settings:
    fixture = tmp_path / "stt.json"
    fixture.write_text(json.dumps(words))
    llm = tmp_path / "llm.json"
    llm.write_text(json.dumps([SEGMENTS]))
    return Settings.load(
        overrides={
            "providers": {"stt": "fake", "llm": "fake"},
            "fake": {"transcript": str(fixture), "llm_responses": str(llm)},
        }
    )


def test_extract_and_slice_audio(sample_video: Path, tmp_path: Path) -> None:
    audio = extract_audio(sample_video, tmp_path / "a.flac")
    assert audio_duration(audio) == pytest.approx(3.0, abs=0.05)
    part = slice_audio(audio, 1.0, 1.5, tmp_path / "part.flac")
    assert audio_duration(part) == pytest.approx(1.5, abs=0.05)
    with pytest.raises(AudioError):
        audio_duration(tmp_path / "missing.flac")


def test_extract_audio_error(tmp_path: Path) -> None:
    bogus = tmp_path / "x.mp4"
    bogus.write_text("nope")
    with pytest.raises(AudioError):
        extract_audio(bogus, tmp_path / "a.flac")
    assert not (tmp_path / "a.flac").exists()


def test_transcribe_step_writes_transcript_and_resumes(sample_video: Path, tmp_path: Path) -> None:
    pipeline = Pipeline(_settings(tmp_path, WORDS), work_root=tmp_path / "work")
    outcome = pipeline.run(sample_video, "w1")
    assert outcome.executed == ["probe", "transcribe", "segment", "blur_detect", "dub", "render",
                                "blur_check"]  # fmt: skip
    assert outcome.stopped_at is None
    ws = pipeline.workspace("w1")
    transcript = Transcript.load(ws.transcript)
    assert [s.text for s in transcript.sentences] == ["Buongiorno a tutti.", "Iniziamo"]
    assert ws.audio.exists()
    assert pipeline.run(None, "w1").executed == []  # resume: nothing redone


def test_empty_transcription_fails_the_step(sample_video: Path, tmp_path: Path) -> None:
    pipeline = Pipeline(_settings(tmp_path, {"duration": 3, "words": []}), tmp_path / "work")
    with pytest.raises(StepFailed, match="non ha restituito parole"):
        pipeline.run(sample_video, "w1")
    assert State.load(pipeline.workspace("w1").state).steps["transcribe"].status == "failed"
