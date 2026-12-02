"""T17 acceptance: on the synthetic webinar every text item is read by OCR at least once."""

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

import pytest
from make_fixture_video import make_fixture

from pillole.blur.ocr import RapidOcrEngine
from pillole.blur.sampler import analysed_frames, decode


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


@pytest.fixture(scope="module")
def fixture(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return make_fixture(tmp_path_factory.mktemp("fx"), duration=60, fps=10, width=1280,
                        height=720)  # fmt: skip


def test_every_ground_truth_item_is_read(fixture: dict[str, Path]) -> None:
    truth = json.loads(fixture["ground_truth"].read_text())
    engine = RapidOcrEngine()
    frames = analysed_frames(decode(fixture["video"], 10, 1280, 720), sample_fps=2, motion_fps=10)
    texts: set[str] = set()
    analysed = 0
    for frame in frames:
        analysed += 1
        texts.update(_norm(line.text) for line in engine.read(frame.image))
    assert analysed < 60 * 10 / 2  # well under every sampled frame
    missing = [
        item["id"] for item in truth["items"]
        if item["category"] != "ui"
        and not any(SequenceMatcher(None, _norm(item["text"]), t).ratio() >= 0.9
                    or _norm(item["text"]) in t for t in texts)
    ]  # fmt: skip
    assert missing == []
