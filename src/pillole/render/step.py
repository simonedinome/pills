"""The `render` pipeline step: one MP4 per pill and language, then the metadata."""

from __future__ import annotations

import logging
from pathlib import Path

from pillole.blur.manifest import Manifest
from pillole.core.probe import SourceInfo
from pillole.core.steps import StepContext, StepFailed, StepNotImplemented, StepResult
from pillole.render.blur_apply import make_filter
from pillole.render.cut import plan_cuts
from pillole.render.encode import even, render_clip
from pillole.render.export import MetadataRow, write_metadata
from pillole.render.naming import OUTPUT_NAME, output_name
from pillole.segment.model import Segments
from pillole.transcribe.audio import audio_duration
from pillole.transcribe.model import Transcript

log = logging.getLogger(__name__)

DEFAULT_OUTPUT_ROOT = Path("output")


def output_dir(ctx: StepContext) -> Path:
    root = Path(ctx.extra.get("output_root", DEFAULT_OUTPUT_ROOT))
    return root / ctx.workspace.webinar_id


def run(ctx: StepContext) -> StepResult:
    settings, ws = ctx.settings, ctx.workspace
    if "en" in settings.languages:
        raise StepNotImplemented("render (en)")  # EN audio and freeze frames arrive with T27
    source = SourceInfo.load(ws.source)
    segments = Segments.load(ws.segments)
    cuts = plan_cuts(segments, Transcript.load(ws.transcript), source.duration, settings.render)
    frame_filter = None
    if settings.blur.enabled:
        if not ws.blur_manifest.exists():
            raise StepFailed(
                "render", "blur attivo ma manca blur/manifest.json: esegui blur detect."
            )
        frame_filter = make_filter(
            Manifest.load(ws.blur_manifest), settings.blur.style, settings.blur.motion_fps,
            (source.width, source.height), (even(source.width), even(source.height)),
        )  # fmt: skip
    out = output_dir(ctx)
    out.mkdir(parents=True, exist_ok=True)
    only_pillola, only_lang = ctx.extra.get("only_pillola"), ctx.extra.get("only_lang")

    wanted = {output_name(c.pillola, c.segment.title_it, lang)
              for c in cuts for lang in settings.languages}  # fmt: skip
    if only_pillola is None and only_lang is None:
        for stale in out.iterdir():
            if OUTPUT_NAME.match(stale.name) and stale.name not in wanted:
                log.info("render: rimuovo la pillola non più presente %s", stale.name)
                stale.unlink()

    rows = []
    for cut in cuts:
        for lang in settings.languages:
            name = output_name(cut.pillola, cut.segment.title_it, lang)
            path = out / name
            if (only_pillola in (None, cut.pillola)) and (only_lang in (None, lang)):
                log.info("render: %s (%.1f s)", name, cut.duration)
                render_clip(
                    Path(source.path), cut.start, cut.end, path,
                    fps=source.fps, width=source.width, height=source.height,
                    settings=settings.render, has_audio=source.audio_codec is not None,
                    frame_filter=frame_filter,
                )  # fmt: skip
            if not path.exists():
                continue
            seg = cut.segment
            rows.append(MetadataRow(
                webinar_id=ws.webinar_id, pillola=cut.pillola, lang=lang, file=name,
                title=getattr(seg, f"title_{lang}"),
                description=getattr(seg, f"description_{lang}"),
                tags=getattr(seg, f"tags_{lang}"), duration=round(audio_duration(path), 1),
                category=ctx.category or "", type=seg.type,
                source_start=round(cut.start, 3), source_end=round(cut.end, 3),
                blur_enabled=settings.blur.enabled,
            ))  # fmt: skip
    if not ctx.category:
        log.warning("render: categoria mancante, usa --category su `pillole run`")
    if not cuts:
        log.warning("render: nessun segmento esportabile in segments.json")
    write_metadata(out, ws.webinar_id, rows)
    return StepResult()
