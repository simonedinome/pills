"""An interrupted OCR pass resumes where it stopped and ends with the same cache."""

import logging
from pathlib import Path

import numpy as np
import pytest
from make_fixture_video import make_fixture

from pillole.blur import step as blur_step
from pillole.blur.ocr import OcrLine, RapidOcrEngine, read_cache
from pillole.core.config import Settings
from pillole.core.probe import probe


class Flaky(RapidOcrEngine):
    """Real OCR that crashes after `limit` frames, like a stopped Codespace."""

    def __init__(self, limit: int | None) -> None:
        super().__init__()
        self.limit, self.calls = limit, 0

    def read(self, image: np.ndarray) -> list[OcrLine]:
        if self.limit is not None and self.calls >= self.limit:
            raise KeyboardInterrupt
        self.calls += 1
        return super().read(image)


def test_interrupted_ocr_resumes_and_matches_a_clean_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fx = make_fixture(tmp_path / "fx", duration=25, fps=10)
    source = probe(fx["video"])
    blur = Settings.load().blur
    shared = Flaky(None)

    monkeypatch.setattr(blur_step, "make_engine", lambda name: shared)
    clean = blur_step.ocr_video(tmp_path / "clean" / "ocr.jsonl", fx["video"], source, blur)

    first = Flaky(limit=4)
    monkeypatch.setattr(blur_step, "make_engine", lambda name: first)
    target = tmp_path / "run" / "ocr.jsonl"
    with pytest.raises(KeyboardInterrupt):
        blur_step.ocr_video(target, fx["video"], source, blur)
    assert not target.exists() and (tmp_path / "run" / "ocr.partial.jsonl").exists()

    second = Flaky(None)
    monkeypatch.setattr(blur_step, "make_engine", lambda name: second)
    caplog.set_level(logging.INFO)
    resumed = blur_step.ocr_video(target, fx["video"], source, blur)
    assert "riprendo l'OCR" in caplog.text
    assert second.calls == len(clean) - 4  # the first 4 frames are not OCR'd again
    assert [f.t for f in resumed] == [f.t for f in clean]
    assert [f.t for f in read_cache(target)] == [f.t for f in clean]

    third = Flaky(limit=0)  # a complete cache is reused: no OCR at all
    monkeypatch.setattr(blur_step, "make_engine", lambda name: third)
    assert len(blur_step.ocr_video(target, fx["video"], source, blur)) == len(clean)
