"""Resumable OCR cache and sampler resume (interrupted blur_detect)."""

import json
from pathlib import Path

import numpy as np

from pillole.blur.ocr import OcrFrame, OcrLine, ResumableCache, read_cache
from pillole.blur.sampler import Frame, analysed_frames

HEADER = {"engine": "rapidocr", "video": {"size": 1, "sha256_ends": "x"},
          "sample_fps": 2, "motion_fps": 10}  # fmt: skip


def _frame(t: float) -> OcrFrame:
    return OcrFrame(t=t, lines=[OcrLine(text=f"riga {t}", box=(0, 0, 10, 10))])


def test_partial_cache_resumes_and_finishes(tmp_path: Path) -> None:
    final = tmp_path / "ocr.jsonl"
    first = ResumableCache(final, HEADER)
    for t in (0.0, 0.5, 1.0):
        first.append(_frame(t))
    first.close()  # interrupted here: no finish()
    assert not final.exists() and first.partial.exists()

    again = ResumableCache(final, HEADER)
    assert again.last_t == 1.0 and len(again.frames) == 3
    again.append(_frame(1.5))
    again.finish()
    assert [f.t for f in read_cache(final)] == [0.0, 0.5, 1.0, 1.5]
    assert not again.partial.exists()
    assert json.loads(final.read_text().splitlines()[0])["engine"] == "rapidocr"


def test_partial_for_another_video_or_settings_is_discarded(tmp_path: Path) -> None:
    final = tmp_path / "ocr.jsonl"
    old = ResumableCache(final, HEADER)
    old.append(_frame(0.0))
    old.close()
    other = ResumableCache(final, {**HEADER, "motion_fps": 5})
    assert other.frames == [] and not other.partial.exists()


def test_torn_last_line_is_dropped(tmp_path: Path) -> None:
    final = tmp_path / "ocr.jsonl"
    cache = ResumableCache(final, HEADER)
    cache.append(_frame(0.0))
    cache.append(_frame(0.5))
    cache.close()
    with cache.partial.open("a") as handle:
        handle.write('{"t": 1.0, "lines": [{"te')  # killed mid-write
    again = ResumableCache(final, HEADER)
    assert [f.t for f in again.frames] == [0.0, 0.5]
    again.append(_frame(1.0))
    again.finish()
    assert [f.t for f in read_cache(final)] == [0.0, 0.5, 1.0]


def _images(n: int, change_at: set[int]) -> list[np.ndarray]:
    img = np.full((90, 160, 3), 240, np.uint8)
    out = []
    for k in range(n):
        if k in change_at:
            img = img.copy()
            img[10 + k % 60 : 20 + k % 60, 10:150] = 0
        out.append(img)
    return out


def test_sampler_resume_matches_an_uninterrupted_pass() -> None:
    images = _images(60, {7, 23, 24, 25, 41})
    frames = [Frame(k / 10, im) for k, im in enumerate(images)]
    full = [round(f.t, 1) for f in analysed_frames(iter(frames), 2, 10)]
    cut = full[2]  # interrupted after the third analysed frame
    k0 = round(cut * 10)
    resumed = [round(f.t, 1) for f in analysed_frames(iter(frames[k0:]), 2, 10,
                                                       first_index=k0, resume=True)]  # fmt: skip
    assert full[:3] + resumed == full


def test_on_frame_reports_every_decoded_frame() -> None:
    seen: list[tuple[float, bool]] = []
    frames = [Frame(k / 10, im) for k, im in enumerate(_images(10, {3}))]
    list(analysed_frames(iter(frames), 2, 10, on_frame=lambda t, a: seen.append((t, a))))
    assert len(seen) == 10 and sum(a for _, a in seen) == 2
