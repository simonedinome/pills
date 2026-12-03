"""Leak check: OCR + detectors on the rendered pills (SPEC-blur, `blur check`).

Every frame is a candidate at `motion_fps`, deduplicated like detection (identical frames give
identical OCR). A hit matching an item the user disabled on purpose is reported as accepted.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from pillole.blur.detect import ClassifyCache, cache_context, detect
from pillole.blur.manifest import Manifest, norm
from pillole.blur.ocr import OcrFrame, make_engine
from pillole.blur.sampler import analysed_frames, decode
from pillole.core import progress
from pillole.core.artifacts import Artifact
from pillole.core.config import Settings
from pillole.core.probe import probe
from pillole.core.protocols import PiiClassifier
from pillole.render.export import Metadata

log = logging.getLogger(__name__)
ACCEPT_WINDOW = 1.0


class Leak(BaseModel):
    file: str
    pillola: int
    lang: str
    t: float  # time in the pill
    source_t: float
    category: str
    text: str
    box: tuple[int, int, int, int]


class LeakReport(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    checked_files: list[str] = Field(default_factory=list)
    leaks: list[Leak] = Field(default_factory=list)
    accepted: list[Leak] = Field(default_factory=list)


def _accepted(leak: Leak, manifest: Manifest | None) -> bool:
    if manifest is None:
        return False
    return any(
        not i.enabled and norm(i.text) == norm(leak.text)
        and i.start - ACCEPT_WINDOW <= leak.source_t < i.end + ACCEPT_WINDOW
        for i in manifest.items
    )  # fmt: skip


def check(
    output_dir: Path,
    settings: Settings,
    classifier: PiiClassifier | None,
    keep: list[str],
    cache_path: Path,
    manifest: Manifest | None,
) -> LeakReport:
    blur = settings.blur
    engine = make_engine(blur.ocr_engine)
    model = str(getattr(classifier, "model", ""))
    cache = ClassifyCache(cache_path, cache_context(classifier, keep, model))
    report = LeakReport()
    rows = Metadata.load(output_dir / "metadata.json").pillole
    with progress.task("controllo delle pillole", sum(r.duration for r in rows), "s") as bar:
        offset = 0.0
        for row in rows:
            video = output_dir / row.file
            info = probe(video)
            frames = [
                OcrFrame(t=round(f.t, 3), lines=engine.read(f.image))
                for f in analysed_frames(decode(video, blur.motion_fps, info.width, info.height),
                                         blur.motion_fps, blur.motion_fps,
                                         on_frame=bar.follow(offset))
            ]  # fmt: skip
            offset += row.duration
            report.checked_files.append(row.file)
            for d in detect(frames, classifier, keep, blur.categories, cache):
                leak = Leak(file=row.file, pillola=row.pillola, lang=row.lang, t=d.t,
                            source_t=row.source_start + d.t, category=d.category, text=d.text,
                            box=d.box)  # fmt: skip
                (report.accepted if _accepted(leak, manifest) else report.leaks).append(leak)
    log.info("blur check: %d file, %d dati leggibili, %d accettati (rimossi a mano)",
             len(report.checked_files), len(report.leaks), len(report.accepted))  # fmt: skip
    return report
