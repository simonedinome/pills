"""Operations behind `pillole blur list/add/remove/restore/report` (the CLI only prints)."""

from __future__ import annotations

from pathlib import Path

from pillole.blur.manifest import Box, Manifest, ManifestItem
from pillole.blur.ocr import read_cache
from pillole.blur.report import write_report
from pillole.blur.review import ListedItem, add_box, add_text, list_items, set_enabled
from pillole.core.config import Settings
from pillole.core.probe import SourceInfo
from pillole.core.workspace import Workspace
from pillole.segment.model import Segments


class BlurError(Exception):
    """User-facing error for the blur review commands (Italian)."""


class BlurReview:
    def __init__(
        self, workspace: Workspace, settings: Settings, pills_dir: Path | None = None
    ) -> None:
        self.ws, self.settings, self.pills_dir = workspace, settings, pills_dir
        if not self.ws.blur_manifest.exists():
            raise BlurError(
                f"Nessun manifest per '{workspace.webinar_id}': esegui prima "
                f"`pillole blur detect {workspace.webinar_id}`."
            )
        self.manifest = Manifest.load(self.ws.blur_manifest)

    def _segments(self) -> Segments | None:
        return Segments.load(self.ws.segments) if self.ws.segments.exists() else None

    def _source(self) -> SourceInfo:
        return SourceInfo.load(self.ws.source)

    def save(self) -> None:
        self.manifest.save(self.ws.blur_manifest)

    def items(self, pillola: int | None = None) -> list[ListedItem]:
        return list_items(self.manifest, self._segments(), pillola)

    def set_enabled(self, ids: list[str], enabled: bool) -> None:
        unknown = set_enabled(self.manifest, ids, enabled)
        if unknown:
            raise BlurError(f"ID inesistenti: {', '.join(unknown)} (vedi `pillole blur list`).")
        self.save()

    def add_text(self, text: str, start: float | None, end: float | None) -> list[ManifestItem]:
        if not self.ws.blur_ocr.exists():
            raise BlurError("OCR non disponibile: esegui prima `pillole blur detect`.")
        source, blur = self._source(), self.settings.blur
        added = add_text(
            self.manifest, list(read_cache(self.ws.blur_ocr)), text, start=start, end=end,
            pad_seconds=blur.pad_seconds, pad_pixels=blur.pad_pixels,
            width=source.width, height=source.height, duration=source.duration,
            motion_fps=blur.motion_fps,
        )  # fmt: skip
        if not added:
            raise BlurError("Testo non trovato nel testo letto a schermo (OCR).")
        self.save()
        return added

    def add_box(self, box: Box, start: float, end: float) -> ManifestItem:
        source = self._source()
        x1, y1, x2, y2 = box
        if x2 > source.width or y2 > source.height:
            raise BlurError(f"Il riquadro esce dal video ({source.width}×{source.height}).")
        if not 0 <= start < end <= source.duration + 1e-3:
            raise BlurError(f"Intervallo non valido: il video dura {source.duration:.1f} s.")
        item = add_box(self.manifest, box, start, end)
        self.save()
        return item

    def report(self) -> Path:
        write_report(self.ws.blur_report, self.ws.webinar_id, Path(self._source().path),
                     self.manifest, self._segments(), self.ws.blur_leakcheck,
                     self.pills_dir)  # fmt: skip
        return self.ws.blur_report
