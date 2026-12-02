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
    return StepResult(cost_usd=cost)
