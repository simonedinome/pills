"""`blur/manifest.json`: what to blur, where and when (schema in SPEC-blur)."""

from __future__ import annotations

import re
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from pillole.core.artifacts import Artifact

Box = tuple[int, int, int, int]
Origin = Literal["auto", "manual_text", "manual_box"]
MATCH_IOU = 0.3


class TrackPoint(BaseModel):
    t: float
    box: Box


class ManifestItem(BaseModel):
    id: str
    origin: Origin
    category: str
    text: str
    track: list[TrackPoint]
    start: float
    end: float
    enabled: bool = True

    def active(self, t: float) -> bool:
        return self.start <= t < self.end

    def box_at(self, t: float, motion_dt: float) -> Box:
        """Box at source time t.

        Screen content changes only at analysed frames, so between two points close in time
        (motion) the union of both boxes covers every intermediate position; across a long
        static gap the box holds the earlier position.
        """
        points = self.track
        if t <= points[0].t:
            return points[0].box
        for a, b in zip(points, points[1:], strict=False):
            if a.t <= t < b.t:
                return union(a.box, b.box) if b.t - a.t <= 1.5 * motion_dt else a.box
        return points[-1].box


class Manifest(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    next_id: int = 1
    items: list[ManifestItem] = Field(default_factory=list)

    def new_id(self) -> str:
        item_id = f"B{self.next_id:04d}"
        self.next_id += 1
        return item_id

    def get(self, item_id: str) -> ManifestItem | None:
        return next((i for i in self.items if i.id == item_id.upper()), None)


def union(a: Box, b: Box) -> Box:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def iou(a: Box, b: Box) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / area if area > 0 else 0.0


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def same_item(a: ManifestItem, b: ManifestItem) -> bool:
    """Same category and text, overlapping in time, and overlapping boxes at some point."""
    if a.category != b.category or norm(a.text) != norm(b.text):
        return False
    if a.end <= b.start or b.end <= a.start:
        return False
    return any(iou(p.box, q.box) >= MATCH_IOU for p in a.track for q in b.track)


def merge(old: Manifest | None, detected: list[ManifestItem]) -> Manifest:
    """Combine a fresh detection with the previous manifest without losing manual decisions.

    Kept as they are: every `manual_*` item and every auto item disabled by hand. A detected
    item matching a disabled one is dropped (the disabled one stands); one matching an
    enabled auto item keeps its ID. IDs are never reused (`next_id` only grows).
    """
    result = Manifest(next_id=old.next_id if old else 1)
    previous = list(old.items) if old else []
    result.items = [i for i in previous if i.origin != "auto" or not i.enabled]
    candidates = [i for i in previous if i.origin == "auto"]
    for item in detected:
        match = next((o for o in candidates if same_item(o, item)), None)
        if match is not None:
            candidates.remove(match)
            if not match.enabled:
                continue
            result.items.append(item.model_copy(update={"id": match.id, "enabled": True}))
        else:
            result.items.append(item.model_copy(update={"id": result.new_id()}))
    result.items.sort(key=lambda i: (i.start, i.id))
    return result
