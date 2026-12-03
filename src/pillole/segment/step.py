"""The `segment` pipeline step."""

from __future__ import annotations

from pillole.core import registry
from pillole.core.steps import StepContext, StepResult
from pillole.segment.segmenter import segment
from pillole.transcribe.model import Transcript


def run(ctx: StepContext) -> StepResult:
    ws = ctx.workspace
    transcript = Transcript.load(ws.transcript)
    segments, cost = segment(transcript, ctx.settings.segment, registry.llm(ctx.settings))
    segments.save(ws.segments)
    by_type: dict[str, int] = {}
    for seg in segments.segments:
        by_type[seg.type] = by_type.get(seg.type, 0) + 1
    details = {
        "model": segments.model, "segments": len(segments.segments), "by_type": by_type,
        "pills": len(segments.pillole),
        "pill_minutes": round(sum(s.duration for s in segments.pillole) / 60, 2),
        "pill_seconds": [round(s.duration, 1) for s in segments.pillole],
    }  # fmt: skip
    return StepResult(cost_usd=cost, details=details)
