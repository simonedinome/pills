"""The `dub` pipeline step: translate → synthesise → plan timing, per exported pill."""

from __future__ import annotations

import logging

from pillole.blur.ocr import read_cache
from pillole.core import registry
from pillole.core.probe import SourceInfo
from pillole.core.steps import StepContext, StepResult
from pillole.dub.synth import synthesize_all
from pillole.dub.timing import Timeline, plan_pill
from pillole.dub.translate import screen_labels, translate
from pillole.render.cut import plan_cuts
from pillole.segment.model import Segments
from pillole.transcribe.model import Transcript

log = logging.getLogger(__name__)


def _ocr_lines(ctx: StepContext) -> list[tuple[float, list[str]]]:
    path = ctx.workspace.blur_ocr
    if not path.exists():
        return []
    return [(f.t, [line.text for line in f.lines]) for f in read_cache(path)]


def run(ctx: StepContext) -> StepResult:
    ws, settings = ctx.workspace, ctx.settings
    source = SourceInfo.load(ws.source)
    transcript = Transcript.load(ws.transcript)
    segments = Segments.load(ws.segments)
    cuts = plan_cuts(segments, transcript, source.duration, settings.render)
    if not cuts:
        Timeline().save(ws.dub_timeline)
        return StepResult(details={"pills": 0})
    llm, tts = registry.llm(settings), registry.synthesizer(settings)
    ocr = _ocr_lines(ctx)
    timeline, cost = Timeline(), 0.0
    for cut in cuts:
        seg = cut.segment
        sentences = transcript.sentences[seg.start_sentence_id : seg.end_sentence_id + 1]
        texts, c1 = translate(
            sentences, llm, glossary=list(settings.dub.glossary),
            screen_labels=screen_labels(ocr, cut.start, cut.end),
            keep_labels=settings.dub.keep_ui_labels_original,
        )  # fmt: skip
        clips, c2 = synthesize_all(texts, tts, ws.dub_clips)
        cost += c1 + c2
        pill = plan_pill(
            segment_id=seg.id, pillola=cut.pillola, cut_start=cut.start, cut_end=cut.end,
            sentences=[(s.id, s.start, s.end, texts[s.id],
                        str(clips[s.id].path.relative_to(ws.dir)), clips[s.id].duration)
                       for s in sentences],
            max_stretch=settings.dub.max_stretch,
        )  # fmt: skip
        stretched = sum(i.stretch > 1.0 for i in pill.items)
        log.info("dub: pillola %d, %d frasi, %d accelerate, %.1f s di fermo immagine",
                 cut.pillola, len(pill.items), stretched, pill.total_freeze)  # fmt: skip
        timeline.pills.append(pill)
    timeline.save(ws.dub_timeline)
    items = [i for p in timeline.pills for i in p.items]
    details = {
        "llm_model": str(getattr(llm, "model", llm.name)), "tts": tts.name,
        "voice": str(getattr(tts, "voice", "")), "pills": len(timeline.pills),
        "sentences": len(items), "stretched": sum(i.stretch > 1.0 for i in items),
        "freeze_seconds": round(sum(p.total_freeze for p in timeline.pills), 2),
        "en_speech_seconds": round(sum(i.clip_duration / i.stretch for i in items), 1),
    }  # fmt: skip
    return StepResult(cost_usd=cost, details=details)
