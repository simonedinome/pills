"""Self-contained `blur/report.html`. It holds personal data: it stays in `work/`, never shared."""

from __future__ import annotations

import base64
import html
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from pillole.blur.manifest import Manifest, ManifestItem, TrackPoint
from pillole.blur.review import pills_of
from pillole.blur.sampler import SamplerError, decode
from pillole.core.artifacts import atomic_write_text
from pillole.core.probe import probe
from pillole.render.export import Metadata, MetadataRow
from pillole.segment.model import Segments

CONTEXT_WIDTH = 960
ZOOM_MARGIN_X, ZOOM_MARGIN_Y = 160, 60
ZOOM_MIN_W, ZOOM_MIN_H = 480, 160

CSS = """
body{font:14px/1.4 system-ui,sans-serif;margin:24px;color:#1d1d1f;background:#fff}
h1{font-size:20px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:4px}
.warn{background:#fde8e8;border:1px solid #e0a0a0;padding:10px 14px;border-radius:6px}
.ok{background:#e8f5e9;border:1px solid #a5d6a7;padding:10px 14px;border-radius:6px}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #eee;padding:6px 8px;
text-align:left;vertical-align:top}th{background:#fafafa}.off{opacity:.45}
img{max-width:100%;border:1px solid #ddd;display:block}code{font-size:13px}
summary{cursor:pointer;color:#555;margin-top:6px}
figure{margin:0 0 10px}figcaption{font-size:12px;color:#555;margin-bottom:3px}
.note{font-size:12px;color:#8a5a00;margin:2px 0}
"""


def _clock(seconds: float) -> str:
    m, s = divmod(seconds, 60)
    return f"{int(m):02d}:{s:04.1f}"


def grab_frame(video: Path, t: float) -> np.ndarray | None:
    """The frame shown at `t`, decoded exactly like detection and render do (fps filter)."""
    info = probe(video)
    try:
        frame = next(decode(video, 10, info.width, info.height, start=t, end=t + 0.5), None)
    except SamplerError:
        return None
    return frame.image.copy() if frame is not None else None


def snapshot_point(item: ManifestItem) -> TrackPoint:
    """The track point that stays on screen longest: avoids frames caught mid-animation."""
    ends = [p.t for p in item.track[1:]] + [item.end]
    return max(zip(item.track, ends, strict=True), key=lambda pe: pe[1] - pe[0].t)[0]


def _jpeg(image: np.ndarray, quality: int) -> str:
    ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return base64.b64encode(jpg.tobytes()).decode() if ok else ""


def _zoom_window(box: tuple[int, int, int, int], width: int, height: int) -> tuple[int, ...]:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    half_w = max((x2 - x1) // 2 + ZOOM_MARGIN_X, ZOOM_MIN_W // 2)
    half_h = max((y2 - y1) // 2 + ZOOM_MARGIN_Y, ZOOM_MIN_H // 2)
    left = min(max(0, cx - half_w), max(0, width - 2 * half_w))
    top = min(max(0, cy - half_h), max(0, height - 2 * half_h))
    return left, top, min(width, left + 2 * half_w), min(height, top + 2 * half_h)


@dataclass(frozen=True)
class Rendered:
    """Rendered pills, to show each item "as it appears in the pill" next to the original."""

    folder: Path
    rows: list[MetadataRow]
    manifest_mtime: float

    @classmethod
    def load(cls, folder: Path | None, manifest_path: Path) -> Rendered | None:
        if folder is None or not (folder / "metadata.json").exists():
            return None
        rows = [r for r in Metadata.load(folder / "metadata.json").pillole
                if (folder / r.file).exists()]  # fmt: skip
        rows.sort(key=lambda r: r.lang != "it")  # Italian first
        mtime = manifest_path.stat().st_mtime if manifest_path.exists() else 0.0
        return cls(folder, rows, mtime)

    def row_at(self, t: float) -> MetadataRow | None:
        return next((r for r in self.rows if r.source_start <= t < r.source_end), None)


def _crop(frame: np.ndarray, window: tuple[int, ...]) -> np.ndarray:
    left, top, right, bottom = window
    h, w = frame.shape[:2]
    return frame[min(top, h) : min(bottom, h), min(left, w) : min(right, w)]


def _figure(caption: str, body: str) -> str:
    return f"<figure><figcaption>{caption}</figcaption>{body}</figure>"


def _img(alt: str, b64: str) -> str:
    return f'<img alt="{alt}" src="data:image/jpeg;base64,{b64}">'


def pictures(video: Path, item: ManifestItem, rendered: Rendered | None) -> str:
    """Original (red box = what gets covered), the same spot in the pill, and the full screen."""
    point = snapshot_point(item)
    frame = grab_frame(video, point.t)
    if frame is None:
        return "—"
    h, w = frame.shape[:2]
    window = _zoom_window(point.box, w, h)
    x1, y1, x2, y2 = point.box
    marked = frame.copy()
    cv2.rectangle(marked, (x1, y1), (x2, y2), (0, 0, 255), 2)
    parts = [_figure("Originale (in rosso: cosa viene oscurato)",
                     _img(item.id, _jpeg(_crop(marked, window), 92)))]  # fmt: skip
    parts.append(_figure("Nella pillola", _after(item, point, window, rendered)))
    scale = min(1.0, CONTEXT_WIDTH / w)
    context = cv2.resize(marked, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    parts.append("<details><summary>mostra schermata intera</summary>"
                 f"{_img(item.id + ' schermata', _jpeg(context, 85))}</details>")  # fmt: skip
    return "".join(parts)


def _after(
    item: ManifestItem, point: TrackPoint, window: tuple[int, ...], rendered: Rendered | None
) -> str:
    if rendered is None:
        return '<p class="note">Pillole non ancora renderizzate (<code>pillole render</code>).</p>'
    row = rendered.row_at(point.t)
    if row is None:
        return '<p class="note">Questo momento non è in nessuna pillola esportata.</p>'
    video = rendered.folder / row.file
    frame = grab_frame(video, point.t - row.source_start)
    if frame is None:
        return '<p class="note">Fotogramma non leggibile dalla pillola.</p>'
    note = ""
    if video.stat().st_mtime < rendered.manifest_mtime:
        note = ('<p class="note">Il blur è cambiato dopo questo render: esegui '
                "<code>pillole render</code> per aggiornare la pillola.</p>")  # fmt: skip
    return f"{note}{_img(item.id + ' nella pillola', _jpeg(_crop(frame, window), 92))}"


def _row(item: ManifestItem, video: Path, rendered: Rendered | None) -> str:
    state = "attivo" if item.enabled else "rimosso"
    return (
        f'<tr class="{"" if item.enabled else "off"}"><td><code>{item.id}</code><br>{state}</td>'
        f"<td>{html.escape(item.category)}<br><small>{item.origin}</small></td>"
        f"<td>{html.escape(item.text) or '<i>riquadro</i>'}</td>"
        f"<td>{_clock(item.start)}–{_clock(item.end)}</td>"
        f"<td>{pictures(video, item, rendered)}</td></tr>"
    )


def _table(items: list[ManifestItem], video: Path, rendered: Rendered | None) -> str:
    if not items:
        return "<p>Nessun elemento.</p>"
    head = "<tr><th>ID</th><th>Categoria</th><th>Testo</th><th>Intervallo</th><th>Frame</th></tr>"
    return f"<table>{head}{''.join(_row(i, video, rendered) for i in items)}</table>"


def _leaks(path: Path) -> str:
    if not path.exists():
        return "<p>Leak check non ancora eseguito (<code>pillole blur check</code>).</p>"
    leaks = json.loads(path.read_text(encoding="utf-8")).get("leaks", [])
    if not leaks:
        return '<p class="ok">Leak check: nessun dato personale leggibile nelle pillole.</p>'
    rows = "".join(
        f"<tr><td>{html.escape(str(x['file']))}</td><td>{_clock(x['t'])}</td>"
        f"<td>{html.escape(x['category'])}</td><td>{html.escape(x['text'])}</td></tr>"
        for x in leaks
    )
    return (f'<div class="warn"><b>Leak check: {len(leaks)} dati personali ancora leggibili.</b>'
            f"<table><tr><th>File</th><th>Tempo</th><th>Categoria</th><th>Testo</th></tr>{rows}"
            "</table></div>")  # fmt: skip


def write_report(
    path: Path, webinar_id: str, video: Path, manifest: Manifest, segments: Segments | None,
    leakcheck: Path, pills_dir: Path | None = None,
) -> None:  # fmt: skip
    rendered = Rendered.load(pills_dir, path.parent / "manifest.json")
    sections = []
    pills = segments.pillole if segments else []
    assigned: set[str] = set()
    for seg in pills:
        items = [i for i in manifest.items if seg.pillola in pills_of(i, segments)]
        assigned.update(i.id for i in items)
        title = html.escape(seg.title_it)
        span = f"{_clock(seg.start)}–{_clock(seg.end)}"
        table = _table(items, video, rendered)
        sections.append(f"<h2>Pillola {seg.pillola}: {title} ({span})</h2>{table}")
    rest = [i for i in manifest.items if i.id not in assigned]
    sections.append(f"<h2>Fuori dalle pillole</h2>{_table(rest, video, rendered)}")
    active = sum(i.enabled for i in manifest.items)
    page = (
        f'<!doctype html><html lang="it"><head><meta charset="utf-8">'
        f"<title>Blur {html.escape(webinar_id)}</title><style>{CSS}</style></head><body>"
        f"<h1>Blur: {html.escape(webinar_id)}</h1>"
        f"<p>{len(manifest.items)} elementi, {active} attivi. Contiene dati personali: "
        f"non condividere questo file.</p>{_leaks(leakcheck)}{''.join(sections)}</body></html>"
    )
    atomic_write_text(path, page)
