from pathlib import Path

import numpy as np
import pytest

from pillole.blur.ocr import OcrFrame, OcrLine, read_cache, write_cache
from pillole.blur.sampler import Frame, analysed_frames, changed_tiles, decode, thumbnail


def _screen() -> np.ndarray:
    img = np.full((720, 1280, 3), 245, np.uint8)
    img[100:120, 100:600] = 40  # a "line of text"
    return img


def test_identical_and_noisy_frames_do_not_change() -> None:
    a = thumbnail(_screen())
    rng = np.random.default_rng(0)
    noisy = np.clip(_screen().astype(int) + rng.integers(-3, 4, (720, 1280, 3)), 0, 255)
    assert changed_tiles(a, a) == 0
    assert changed_tiles(a, thumbnail(noisy.astype(np.uint8))) == 0


def test_small_popup_is_a_change() -> None:
    popup = _screen()
    popup[600:640, 1100:1220] = 0  # 120×40 px tooltip, < 1% of the frame
    assert changed_tiles(thumbnail(_screen()), thumbnail(popup)) >= 1


def _frames(images: list[np.ndarray], fps: float = 10) -> list[Frame]:
    return [Frame(k / fps, img) for k, img in enumerate(images)]


def test_static_video_is_analysed_once() -> None:
    picked = list(analysed_frames(iter(_frames([_screen()] * 50)), sample_fps=2, motion_fps=10))
    assert [f.t for f in picked] == [0.0]


def test_change_on_grid_and_scroll_at_full_rate() -> None:
    base = _screen()
    images = [base] * 10
    for k in range(10):  # 1 s of scrolling: content moves 8 px per frame
        moved = np.full_like(base, 245)
        moved[100 + 8 * (k + 1) : 120 + 8 * (k + 1), 100:600] = 40
        images.append(moved)
    images += [images[-1]] * 10
    picked = [round(f.t, 1) for f in analysed_frames(iter(_frames(images)), 2, 10)]
    assert picked[0] == 0.0
    assert [t for t in picked if 1.0 <= t < 2.0] == [round(1.0 + k / 10, 1) for k in range(10)]
    assert not [t for t in picked if t >= 2.0]  # static again: nothing new to read


def test_decode_times(sample_video: Path) -> None:
    frames = list(decode(sample_video, 10, 320, 240, start=1.0, end=2.0))
    assert len(frames) == pytest.approx(10, abs=1)
    assert frames[0].t == 1.0 and frames[1].t == pytest.approx(1.1)
    assert frames[0].image.shape == (240, 320, 3)


def test_cache_roundtrip(tmp_path: Path) -> None:
    frames = [OcrFrame(t=0.5, lines=[OcrLine(text="ciao", box=(1, 2, 3, 4), score=0.9)])]
    path = tmp_path / "blur" / "ocr.jsonl"
    assert write_cache(path, "rapidocr", iter(frames)) == 1
    assert list(read_cache(path)) == frames
    assert not list(path.parent.glob(".*"))
