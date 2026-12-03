"""Per-webinar workspace layout under `work/<webinar_id>/`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_WEBINAR_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
TEMP_SUFFIX = ".tmp"


class WorkspaceError(Exception):
    """Invalid webinar id or workspace layout."""


@dataclass(frozen=True)
class Workspace:
    root: Path
    webinar_id: str

    def __post_init__(self) -> None:
        if not _WEBINAR_ID.match(self.webinar_id) or ".." in self.webinar_id:
            raise WorkspaceError(
                f"webinar id non valido: {self.webinar_id!r} "
                "(lettere, cifre, '.', '_', '-'; max 100 caratteri)"
            )

    @property
    def dir(self) -> Path:
        return self.root / self.webinar_id

    @property
    def state(self) -> Path:
        return self.dir / "state.json"

    @property
    def source(self) -> Path:
        return self.dir / "source.json"

    @property
    def audio(self) -> Path:
        return self.dir / "audio.flac"

    @property
    def transcript(self) -> Path:
        return self.dir / "transcript.json"

    @property
    def segments(self) -> Path:
        return self.dir / "segments.json"

    @property
    def blur_dir(self) -> Path:
        return self.dir / "blur"

    @property
    def blur_manifest(self) -> Path:
        return self.blur_dir / "manifest.json"

    @property
    def blur_ocr(self) -> Path:
        return self.blur_dir / "ocr.jsonl"

    @property
    def blur_frames(self) -> Path:
        return self.blur_dir / "frames"

    @property
    def blur_report(self) -> Path:
        return self.blur_dir / "report.html"

    @property
    def blur_leakcheck(self) -> Path:
        return self.blur_dir / "leakcheck.json"

    @property
    def dub_dir(self) -> Path:
        return self.dir / "dub"

    @property
    def dub_timeline(self) -> Path:
        return self.dub_dir / "timeline.json"

    @property
    def dub_clips(self) -> Path:
        return self.dub_dir / "clips"

    @property
    def logs(self) -> Path:
        return self.dir / "logs"

    def exists(self) -> bool:
        return self.dir.is_dir()

    def ensure(self) -> Workspace:
        """Create the directory tree and drop temp files left by interrupted atomic writes."""
        for directory in (self.dir, self.blur_frames, self.dub_clips):
            directory.mkdir(parents=True, exist_ok=True)
        for stale in self.dir.rglob(f".*{TEMP_SUFFIX}"):
            stale.unlink(missing_ok=True)
        return self
