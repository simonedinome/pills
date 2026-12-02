"""Frame filter that paints the manifest's enabled boxes, in source time (SPEC-render step 2)."""

from __future__ import annotations

import bisect

import cv2
import numpy as np

from pillole.blur.manifest import Manifest
from pillole.render.encode import FrameFilter

FILL = (40, 40, 40)
PIXEL_BLOCK = 12


def _paint(frame: np.ndarray, box: tuple[int, int, int, int], style: str) -> None:
    x1, y1, x2, y2 = box
    region = frame[y1:y2, x1:x2]
    if region.size == 0:
        return
    if style == "solid":
        region[:] = FILL
    elif style == "pixelate":
        h, w = region.shape[:2]
        small = cv2.resize(region, (max(1, w // PIXEL_BLOCK), max(1, h // PIXEL_BLOCK)),
                           interpolation=cv2.INTER_AREA)  # fmt: skip
        region[:] = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    else:  # gaussian: shrink first so the blur is heavy enough not to be reversible
        h, w = region.shape[:2]
        small = cv2.resize(region, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
        region[:] = cv2.GaussianBlur(cv2.resize(small, (w, h)), (0, 0), sigmaX=max(h, 4) / 2)


def make_filter(
    manifest: Manifest,
    style: str,
    motion_fps: float,
    source_size: tuple[int, int],
    frame_size: tuple[int, int],
) -> FrameFilter | None:
    """None when nothing is enabled, so render can skip the per-frame work."""
    items = sorted((i for i in manifest.items if i.enabled), key=lambda i: i.start)
    if not items:
        return None
    starts = [i.start for i in items]
    sx, sy = frame_size[0] / source_size[0], frame_size[1] / source_size[1]
    fw, fh = frame_size
    dt = 1 / motion_fps

    def apply(frame: np.ndarray, t: float) -> np.ndarray:
        for item in items[: bisect.bisect_right(starts, t)]:
            if not item.active(t):
                continue
            x1, y1, x2, y2 = item.box_at(t, dt)
            box = (max(0, int(x1 * sx)), max(0, int(y1 * sy)),
                   min(fw, int(np.ceil(x2 * sx))), min(fh, int(np.ceil(y2 * sy))))  # fmt: skip
            _paint(frame, box, style)
        return frame

    return apply
