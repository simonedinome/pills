"""Shared fixtures for integration tests."""

import json
from pathlib import Path

import pytest

from pillole import Pipeline, Settings

SPOKEN = "Benvenuti al webinar di Giulia Ferraris"
ALTRO = {
    "start_sentence_id": 0, "end_sentence_id": 0, "type": "altro",
    "title_it": "Saluti", "title_en": "Greetings",
    "description_it": "Saluto iniziale.", "description_en": "Opening greeting.",
    "tags_it": ["saluti", "inizio", "webinar"], "tags_en": ["greetings", "start", "webinar"],
}  # fmt: skip


def make_fake_pipeline(tmp_path: Path, *, exported: bool = False) -> Pipeline:
    """Offline pipeline on the 3 s sample: one `altro` segment, or one exported pill dubbed."""
    words = [{"text": w, "start": 0.1 + i * 0.3, "end": 0.3 + i * 0.3}
             for i, w in enumerate((SPOKEN + ".").split())]  # fmt: skip
    (tmp_path / "stt.json").write_text(json.dumps({"duration": 3, "words": words}))
    segment = {**ALTRO, "type": "tutorial"} if exported else ALTRO
    answers: list[dict[str, object]] = [{"segments": [segment]}]
    if exported:
        answers.append({"sentences": [{"id": 0, "text_en": "Welcome to the webinar."}]})
    (tmp_path / "llm.json").write_text(json.dumps(answers))
    settings = Settings.load(overrides={
        "providers": {"stt": "fake", "llm": "fake", "tts": "fake", "pii": "fake"},
        "fake": {"transcript": str(tmp_path / "stt.json"),
                 "llm_responses": str(tmp_path / "llm.json")},
        "blur": {"enabled": False}, "segment": {"min_seconds": 1},
    })  # fmt: skip
    return Pipeline(settings, work_root=tmp_path / "work", output_root=tmp_path / "out",
                    command="pillole run video.mp4 --webinar-id w1")  # fmt: skip


@pytest.fixture
def fake_pipeline(tmp_path: Path) -> Pipeline:
    return make_fake_pipeline(tmp_path)


@pytest.fixture
def spoken_text() -> str:
    """What the fake transcript says: run logs must never contain it."""
    return SPOKEN
