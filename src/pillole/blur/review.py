"""Manual review of the manifest: list, add (by text or box), remove/restore, report data."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from pillole.blur.detect import Detection, Span, sub_box
from pillole.blur.manifest import Box, Manifest, ManifestItem, TrackPoint
from pillole.blur.ocr import OcrFrame
from pillole.blur.track import track
from pillole.segment.model import Segments

FUZZY_RATIO = 0.85
MANUAL_CATEGORY = "manuale"


@dataclass(frozen=True)
class ListedItem:
    item: ManifestItem
    pillole: list[int]


def pills_of(item: ManifestItem, segments: Segments | None) -> list[int]:
    if segments is None:
        return []
    return [s.pillola for s in segments.pillole
            if s.pillola is not None and item.start < s.end and s.start < item.end]  # fmt: skip


def list_items(
    manifest: Manifest, segments: Segments | None, pillola: int | None = None
) -> list[ListedItem]:
    rows = [ListedItem(i, pills_of(i, segments)) for i in manifest.items]
    return [r for r in rows if pillola is None or pillola in r.pillole]


def set_enabled(manifest: Manifest, ids: list[str], enabled: bool) -> list[str]:
    """Toggle items; nothing is ever deleted. Return the IDs that do not exist."""
    unknown = []
    for item_id in ids:
        item = manifest.get(item_id)
        if item is None:
            unknown.append(item_id)
        else:
            item.enabled = enabled
    return unknown


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def match_span(query: str, line: str) -> tuple[int, int] | None:
    """Character span of `query` in `line`: exact (case-insensitive) or fuzzy (ratio ≥ 0.85)."""
    q, low = _norm(query), line.lower()
    pos = low.find(q)
    if pos >= 0:
        return pos, pos + len(q)
    best: tuple[float, int, int] = (0.0, 0, 0)
    for size in range(max(1, len(q) - 2), len(q) + 3):
        for start in range(0, max(1, len(low) - size + 1)):
            ratio = SequenceMatcher(None, q, low[start : start + size]).ratio()
            if ratio > best[0]:
                best = (ratio, start, start + size)
    return (best[1], best[2]) if best[0] >= FUZZY_RATIO else None


def add_text(
    manifest: Manifest,
    frames: list[OcrFrame],
    query: str,
    *,
    start: float | None,
    end: float | None,
    pad_seconds: float,
    pad_pixels: int,
    width: int,
    height: int,
    duration: float,
    motion_fps: float = 10.0,
) -> list[ManifestItem]:
    """Find `query` in the saved OCR and add `manual_text` items wherever it appears."""

    detections = []
    for f in frames:
        if (start is not None and f.t < start) or (end is not None and f.t >= end):
            continue
        for line in f.lines:
            span = match_span(query, line.text)
            if span:
                box = sub_box(line.box, line.text, Span(MANUAL_CATEGORY, *span))
                detections.append(Detection(f.t, MANUAL_CATEGORY, query, box))
    items = track(detections, [f.t for f in frames], pad_seconds=pad_seconds,
                  pad_pixels=pad_pixels, width=width, height=height, duration=duration,
                  motion_fps=motion_fps)  # fmt: skip
    added = []
    for item in items:
        new = item.model_copy(update={"id": manifest.new_id(), "origin": "manual_text"})
        manifest.items.append(new)
        added.append(new)
    manifest.items.sort(key=lambda i: (i.start, i.id))
    return added


def add_box(manifest: Manifest, box: Box, start: float, end: float) -> ManifestItem:
    item = ManifestItem(
        id=manifest.new_id(), origin="manual_box", category=MANUAL_CATEGORY, text="",
        track=[TrackPoint(t=start, box=box)], start=start, end=end,
    )  # fmt: skip
    manifest.items.append(item)
    manifest.items.sort(key=lambda i: (i.start, i.id))
    return item
