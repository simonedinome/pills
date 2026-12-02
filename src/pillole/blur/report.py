"""Self-contained `blur/report.html`. It holds personal data: it stays in `work/`, never shared."""

from __future__ import annotations

import base64
import html
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from pillole.blur.manifest import Manifest, ManifestItem
from pillole.blur.review import pills_of
from pillole.core.artifacts import atomic_write_text
from pillole.segment.model import Segments

THUMB_WIDTH = 480

CSS = """
body{font:14px/1.4 system-ui,sans-serif;margin:24px;color:#1d1d1f;background:#fff}
h1{font-size:20px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:4px}
.warn{background:#fde8e8;border:1px solid #e0a0a0;padding:10px 14px;border-radius:6px}
.ok{background:#e8f5e9;border:1px solid #a5d6a7;padding:10px 14px;border-radius:6px}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #eee;padding:6px 8px;
text-align:left;vertical-align:top}th{background:#fafafa}.off{opacity:.45}
img{max-width:100%;width:480px;border:1px solid #ddd}code{font-size:13px}
"""


def _clock(seconds: float) -> str:
    m, s = divmod(seconds, 60)
    return f"{int(m):02d}:{s:04.1f}"


def grab_frame(video: Path, t: float) -> np.ndarray | None:
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
           "-f", "image2pipe", "-vcodec", "png", "pipe:1"]  # fmt: skip
    data = subprocess.run(cmd, capture_output=True, check=False).stdout
    if not data:
        return None
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return image if image is not None else None


def thumbnail(video: Path, item: ManifestItem) -> str:
    point = item.track[len(item.track) // 2]
    frame = grab_frame(video, point.t)
    if frame is None:
        return ""
    x1, y1, x2, y2 = point.box
    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 3)
    scale = THUMB_WIDTH / frame.shape[1]
    small = cv2.resize(frame, (THUMB_WIDTH, int(frame.shape[0] * scale)))
    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return base64.b64encode(jpg.tobytes()).decode() if ok else ""


def _row(item: ManifestItem, video: Path) -> str:
    img = thumbnail(video, item)
    pic = f'<img alt="{item.id}" src="data:image/jpeg;base64,{img}">' if img else "—"
    state = "attivo" if item.enabled else "rimosso"
    return (
        f'<tr class="{"" if item.enabled else "off"}"><td><code>{item.id}</code><br>{state}</td>'
        f"<td>{html.escape(item.category)}<br><small>{item.origin}</small></td>"
        f"<td>{html.escape(item.text) or '<i>riquadro</i>'}</td>"
        f"<td>{_clock(item.start)}–{_clock(item.end)}</td><td>{pic}</td></tr>"
    )


def _table(items: list[ManifestItem], video: Path) -> str:
    if not items:
        return "<p>Nessun elemento.</p>"
    head = "<tr><th>ID</th><th>Categoria</th><th>Testo</th><th>Intervallo</th><th>Frame</th></tr>"
    return f"<table>{head}{''.join(_row(i, video) for i in items)}</table>"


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
    leakcheck: Path,
) -> None:  # fmt: skip
    sections = []
    pills = segments.pillole if segments else []
    assigned: set[str] = set()
    for seg in pills:
        items = [i for i in manifest.items if seg.pillola in pills_of(i, segments)]
        assigned.update(i.id for i in items)
        title = html.escape(seg.title_it)
        span = f"{_clock(seg.start)}–{_clock(seg.end)}"
        sections.append(f"<h2>Pillola {seg.pillola}: {title} ({span})</h2>{_table(items, video)}")
    rest = [i for i in manifest.items if i.id not in assigned]
    sections.append(f"<h2>Fuori dalle pillole</h2>{_table(rest, video)}")
    active = sum(i.enabled for i in manifest.items)
    page = (
        f'<!doctype html><html lang="it"><head><meta charset="utf-8">'
        f"<title>Blur {html.escape(webinar_id)}</title><style>{CSS}</style></head><body>"
        f"<h1>Blur: {html.escape(webinar_id)}</h1>"
        f"<p>{len(manifest.items)} elementi, {active} attivi. Contiene dati personali: "
        f"non condividere questo file.</p>{_leaks(leakcheck)}{''.join(sections)}</body></html>"
    )
    atomic_write_text(path, page)
