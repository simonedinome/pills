"""The `blur_detect` pipeline step: sample → OCR → detect → track → merge into the manifest."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from pathlib import Path

from pillole.blur.detect import ClassifyCache, cache_context, detect
from pillole.blur.leakcheck import check
from pillole.blur.manifest import Manifest, merge
from pillole.blur.ocr import OcrFrame, make_engine, read_cache, write_cache
from pillole.blur.report import write_report
from pillole.blur.sampler import analysed_frames, decode
from pillole.blur.track import track
from pillole.core import registry
from pillole.core.probe import SourceInfo
from pillole.core.steps import StepContext, StepFailed, StepResult
from pillole.render.step import output_dir
from pillole.segment.model import Segments

log = logging.getLogger(__name__)


def keep_list(ctx: StepContext) -> list[str]:
    names = [ctx.presenter] if ctx.presenter else []
    return names + list(ctx.settings.blur.keep_visible.names)


def run(ctx: StepContext) -> StepResult:
    ws, blur = ctx.workspace, ctx.settings.blur
    source = SourceInfo.load(ws.source)
    engine = make_engine(blur.ocr_engine)
    started = time.monotonic()

    def ocr() -> Iterator[OcrFrame]:
        frames = decode(Path(source.path), blur.motion_fps, source.width, source.height)
        for frame in analysed_frames(frames, blur.sample_fps, blur.motion_fps):
            yield OcrFrame(t=round(frame.t, 3), lines=engine.read(frame.image))

    count = write_cache(ws.blur_ocr, engine.name, ocr())
    log.info("blur: OCR su %d frame in %.0f s", count, time.monotonic() - started)

    frames = list(read_cache(ws.blur_ocr))
    keep = keep_list(ctx)
    classifier = registry.pii_classifier(ctx.settings)
    model = str(getattr(classifier, "model", ""))
    cache = ClassifyCache(
        ws.blur_dir / "classify_cache.json", cache_context(classifier, keep, model)
    )
    detections = detect(frames, classifier, keep, blur.categories, cache)
    items = track(
        detections, [f.t for f in frames],
        pad_seconds=blur.pad_seconds, pad_pixels=blur.pad_pixels,
        width=source.width, height=source.height, duration=source.duration,
        motion_fps=blur.motion_fps,
    )  # fmt: skip
    old = Manifest.load(ws.blur_manifest) if ws.blur_manifest.exists() else None
    manifest = merge(old, items)
    manifest.save(ws.blur_manifest)
    enabled = sum(i.enabled for i in manifest.items)
    log.info("blur: %d elementi nel manifest (%d attivi)", len(manifest.items), enabled)
    return StepResult(cost_usd=float(getattr(classifier, "cost_usd", 0.0)))


def run_check(ctx: StepContext) -> StepResult:
    """The `blur_check` step: leak check on the rendered pills, then refresh the report."""
    ws = ctx.workspace
    classifier = registry.pii_classifier(ctx.settings)
    manifest = Manifest.load(ws.blur_manifest) if ws.blur_manifest.exists() else None
    report = check(output_dir(ctx), ctx.settings, classifier, keep_list(ctx),
                   ws.blur_dir / "classify_cache.json", manifest)  # fmt: skip
    report.save(ws.blur_leakcheck)
    if manifest is not None:
        segments = Segments.load(ws.segments) if ws.segments.exists() else None
        source = SourceInfo.load(ws.source)
        write_report(ws.blur_report, ws.webinar_id, Path(source.path), manifest, segments,
                     ws.blur_leakcheck, output_dir(ctx))  # fmt: skip
    if report.leaks:
        raise StepFailed(
            "blur_check",
            f"{len(report.leaks)} dati personali ancora leggibili nelle pillole: "
            f"vedi {ws.blur_report} (poi `pillole blur add` / `pillole render`).",
        )
    return StepResult(cost_usd=float(getattr(classifier, "cost_usd", 0.0)))
