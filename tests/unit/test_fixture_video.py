"""The synthetic webinar generator (scripts/make_fixture_video.py) is deterministic and its
ground truth matches what is drawn."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from make_fixture_video import make_fixture


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fx")
    make_fixture(out, duration=40, fps=5)
    return out


def _frame(video: Path, t: float) -> np.ndarray:
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, img = cap.read()
    assert ok
    return img


def test_deterministic_sidecars(fixture_dir: Path, tmp_path: Path) -> None:
    again = make_fixture(tmp_path, duration=40, fps=5)
    for key in ("stt", "ground_truth"):
        assert (fixture_dir / f"{key}.json").read_text() == again[key].read_text()


def test_ground_truth_covers_every_category(fixture_dir: Path) -> None:
    truth = json.loads((fixture_dir / "ground_truth.json").read_text())
    cats = {i["category"] for i in truth["items"]}
    assert {"person_name", "email", "booking_number", "rewards_number", "phone", "card_number",
            "address", "presenter", "hotel_name", "price"} <= cats  # fmt: skip
    presenter = next(i for i in truth["items"] if i["category"] == "presenter")
    assert presenter["keep"] and len(presenter["frames"]) == 200  # visible in every frame


def test_boxes_contain_drawn_text(fixture_dir: Path) -> None:
    truth = json.loads((fixture_dir / "ground_truth.json").read_text())
    card = next(i for i in truth["items"] if i["category"] == "card_number")
    t, x1, y1, x2, y2 = card["frames"][len(card["frames"]) // 2]
    img = _frame(fixture_dir / "video.mp4", t)
    inside = img[int(y1) : int(y2), int(x1) : int(x2)]
    assert inside.min() < 100  # dark text pixels inside the box on a white popup


def test_popup_occludes_table_rows(fixture_dir: Path) -> None:
    truth = json.loads((fixture_dir / "ground_truth.json").read_text())
    popup_t = {f[0] for f in next(i for i in truth["items"] if i["id"] == "p_card")["frames"]}
    hidden = [i for i in truth["items"] if i["id"] == "r11_price"]
    assert hidden and not popup_t & {f[0] for f in hidden[0]["frames"]}


def test_scripted_transcript_spans_the_video(fixture_dir: Path) -> None:
    words = json.loads((fixture_dir / "stt.json").read_text())["words"]
    assert words[0]["start"] >= 1.0 and words[-1]["end"] <= 40
    assert all(a["end"] <= b["start"] for a, b in zip(words, words[1:], strict=False))
