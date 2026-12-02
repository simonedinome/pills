"""Adaptive frame sampling with tiled change detection.

ffmpeg decodes at `motion_fps`. A frame is analysed when it is on the `sample_fps` grid or inside a
motion window, and only if some tile of a small grey thumbnail changed since the last analysed
frame: screen recordings are mostly static, so most sampled frames are skipped.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

THUMB_W, THUMB_H = 160, 90
TILE = 10  # thumbnail pixels per tile side: a 16×9 grid
PIXEL_DELTA = 25  # grey-level difference that counts a thumbnail pixel as changed
PIXELS_PER_TILE = 2  # changed pixels that make a tile changed


class SamplerError(Exception):
    """The video cannot be decoded for analysis."""


@dataclass(frozen=True)
class Frame:
    t: float
    image: np.ndarray


def thumbnail(image: np.ndarray) -> np.ndarray:
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (THUMB_W, THUMB_H), interpolation=cv2.INTER_AREA)


def changed_tiles(a: np.ndarray, b: np.ndarray) -> int:
    """Number of 10×10 thumbnail tiles that differ between two thumbnails."""
    moved = cv2.absdiff(a, b) > PIXEL_DELTA
    per_tile = moved.reshape(THUMB_H // TILE, TILE, THUMB_W // TILE, TILE).sum(axis=(1, 3))
    return int((per_tile >= PIXELS_PER_TILE).sum())


def decode(
    video: Path, fps: float, width: int, height: int, start: float = 0.0, end: float | None = None
) -> Iterator[Frame]:
    """Frames of `video` at constant `fps`, as BGR arrays, with their source time."""
    if shutil.which("ffmpeg") is None:
        raise SamplerError("ffmpeg non trovato.")
    w, h = width - width % 2, height - height % 2
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(video)]
    if end is not None:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += ["-an", "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "pipe:1"]  # fmt: skip
    size = w * h * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None and proc.stderr is not None
    k = 0
    try:
        while len(chunk := proc.stdout.read(size)) == size:
            yield Frame(start + k / fps, np.frombuffer(chunk, np.uint8).reshape(h, w, 3))
            k += 1
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode(errors="replace").strip()
        proc.stderr.close()
        rc = proc.wait()
    if rc != 0 or k == 0:
        raise SamplerError(f"impossibile decodificare {video.name}: {err[-300:] or 'nessun frame'}")


def analysed_frames(
    frames: Iterator[Frame],
    sample_fps: float,
    motion_fps: float,
    *,
    first_index: int = 0,
    resume: bool = False,
    on_frame: Callable[[float, bool], None] | None = None,
) -> Iterator[Frame]:
    """Select the frames worth OCR: on the sample grid or in motion, and changed since last OCR.

    `first_index` is the index of the first decoded frame on the `motion_fps` grid (so the sample
    grid stays aligned when decoding starts mid-video). With `resume`, the first frame is the last
    one already analysed: it seeds the comparison and is not yielded again. `on_frame(t, analysed)`
    is called for every decoded frame (progress reporting).
    """
    step = max(1, round(motion_fps / sample_fps))
    last_thumb: np.ndarray | None = None
    prev_thumb: np.ndarray | None = None
    moving = False
    for k, frame in enumerate(frames, start=first_index):
        thumb = thumbnail(frame.image)
        if resume and k == first_index:
            last_thumb = prev_thumb = thumb
            continue
        motion = prev_thumb is not None and changed_tiles(thumb, prev_thumb) > 0
        candidate = k % step == 0 or motion or moving
        moving, prev_thumb = motion, thumb
        selected = candidate and (last_thumb is None or changed_tiles(thumb, last_thumb) > 0)
        if on_frame is not None:
            on_frame(frame.t, selected)
        if selected:
            last_thumb = thumb
            yield frame
