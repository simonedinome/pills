"""Link per-frame detections into items with a time range (SPEC-blur step 5)."""

from __future__ import annotations

from dataclasses import dataclass, field

from pillole.blur.detect import Detection
from pillole.blur.manifest import Box, ManifestItem, TrackPoint, iou, norm

MAX_FRAME_GAP = 2  # analysed frames an item may be missed by OCR and still continue
LINK_IOU = 0.3


@dataclass
class _Track:
    category: str
    text: str
    points: list[tuple[int, float, Box]] = field(default_factory=list)  # (frame idx, t, box)


def _near(a: Box, b: Box) -> bool:
    if iou(a, b) > LINK_IOU:
        return True
    height = max(a[3] - a[1], b[3] - b[1], 1)
    ca, cb = ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    return abs(ca[0] - cb[0]) <= height and abs(ca[1] - cb[1]) <= 4 * height


def _pad(box: Box, pixels: int, width: int, height: int) -> Box:
    x1, y1, x2, y2 = box
    return (
        max(0, x1 - pixels),
        max(0, y1 - pixels),
        min(width, x2 + pixels),
        min(height, y2 + pixels),
    )


def track(
    detections: list[Detection],
    analysed_times: list[float],
    *,
    pad_seconds: float,
    pad_pixels: int,
    width: int,
    height: int,
    duration: float,
) -> list[ManifestItem]:
    """Group detections into auto items (IDs are assigned later by `manifest.merge`)."""
    index = {t: i for i, t in enumerate(analysed_times)}
    done: list[_Track] = []
    open_tracks: dict[tuple[str, str], list[_Track]] = {}
    for d in sorted(detections, key=lambda d: d.t):
        k = index[d.t]
        key = (d.category, norm(d.text))
        tracks = open_tracks.setdefault(key, [])
        best = None
        for tr in tracks:
            last_k, _, last_box = tr.points[-1]
            linkable = last_k < k and k - last_k <= MAX_FRAME_GAP and _near(last_box, d.box)
            better = best is None or iou(last_box, d.box) > iou(best.points[-1][2], d.box)
            if linkable and better:
                best = tr
        if best is None:
            best = _Track(d.category, d.text)
            tracks.append(best)
        best.points.append((k, d.t, d.box))
        for tr in [t for t in tracks if k - t.points[-1][0] > MAX_FRAME_GAP]:
            tracks.remove(tr)
            done.append(tr)
    for tracks in open_tracks.values():
        done.extend(tracks)

    items = []
    for tr in done:
        last_k = tr.points[-1][0]
        until = analysed_times[last_k + 1] if last_k + 1 < len(analysed_times) else duration
        items.append(ManifestItem(
            id="", origin="auto", category=tr.category, text=tr.text,
            track=[TrackPoint(t=t, box=_pad(b, pad_pixels, width, height))
                   for _, t, b in tr.points],
            start=max(0.0, tr.points[0][1] - pad_seconds),
            end=min(duration, until + pad_seconds),
        ))  # fmt: skip
    return sorted(items, key=lambda i: i.start)
