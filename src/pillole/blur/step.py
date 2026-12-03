"""The `blur_detect` pipeline step: sample → OCR → detect → track → merge into the manifest."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from pillole.blur.detect import ClassifyCache, cache_context, detect
from pillole.blur.leakcheck import check
from pillole.blur.manifest import Manifest, merge
from pillole.blur.ocr import (
    OcrFrame,
    ResumableCache,
    complete_cache_matches,
    make_engine,
    read_cache,
    video_signature,
)
from pillole.blur.report import write_report
from pillole.blur.sampler import analysed_frames, decode
from pillole.blur.track import track
from pillole.core import progress, registry
from pillole.core.config import BlurSettings
from pillole.core.probe import SourceInfo
from pillole.core.steps import StepContext, StepFailed, StepResult
from pillole.render.step import output_dir
from pillole.segment.model import Segments

log = logging.getLogger(__name__)


def keep_list(ctx: StepContext) -> list[str]:
    names = [ctx.presenter] if ctx.presenter else []
    return names + list(ctx.settings.blur.keep_visible.names)


def ocr_video(
    cache_path: Path, video: Path, source: SourceInfo, blur: BlurSettings
) -> list[OcrFrame]:
    """OCR of the analysed frames, resumable: an interrupted pass continues where it stopped."""
    header = {
        "engine": blur.ocr_engine, "video": video_signature(video),
        "sample_fps": blur.sample_fps, "motion_fps": blur.motion_fps,
    }  # fmt: skip
    cache = ResumableCache(cache_path, header)
    if complete_cache_matches(cache_path, cache.header):
        log.info("blur: OCR già completo per questo video, lo riuso")
        return list(read_cache(cache_path))
    start, first_index = 0.0, 0
    if cache.last_t is not None:
        start = cache.last_t
        first_index = round(start * blur.motion_fps)
        log.info("blur: riprendo l'OCR da %s (%d frame già analizzati)",
                 _clock(start), len(cache.frames))  # fmt: skip
    engine = make_engine(blur.ocr_engine)
    started = time.monotonic()
    decoded = decode(video, blur.motion_fps, source.width, source.height, start=start)
    try:
        with progress.task("OCR del video", source.duration, "s") as bar:
            bar.resume_from(start)
            for frame in analysed_frames(decoded, blur.sample_fps, blur.motion_fps,
                                         first_index=first_index, resume=start > 0,
                                         on_frame=bar.follow()):  # fmt: skip
                cache.append(OcrFrame(t=round(frame.t, 3), lines=engine.read(frame.image)))
    finally:
        cache.close()
    cache.finish()
    log.info("blur: OCR su %d frame in %.0f s", len(cache.frames), time.monotonic() - started)
    return cache.frames


def _clock(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def run(ctx: StepContext) -> StepResult:
    ws, blur = ctx.workspace, ctx.settings.blur
    source = SourceInfo.load(ws.source)
    frames = ocr_video(ws.blur_ocr, Path(source.path), source, blur)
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
    by_category: dict[str, int] = {}
    for item in manifest.items:
        by_category[item.category] = by_category.get(item.category, 0) + 1
    details = {
        "ocr_engine": blur.ocr_engine, "classifier": classifier.name, "model": model,
        "frames_analysed": len(frames),
        "distinct_lines": len({line.text for f in frames for line in f.lines}),
        "detections": len(detections), "items": len(manifest.items), "items_enabled": enabled,
        "items_by_category": by_category,
    }  # fmt: skip
    return StepResult(cost_usd=float(getattr(classifier, "cost_usd", 0.0)), details=details)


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
    details = {"files": len(report.checked_files), "leaks": len(report.leaks),
               "accepted": len(report.accepted)}  # fmt: skip
    return StepResult(cost_usd=float(getattr(classifier, "cost_usd", 0.0)), details=details)
