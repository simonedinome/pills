"""The `transcribe` pipeline step."""

from __future__ import annotations

from pathlib import Path

from pillole.core import registry
from pillole.core.probe import SourceInfo
from pillole.core.steps import StepContext, StepFailed, StepResult
from pillole.transcribe.audio import extract_audio
from pillole.transcribe.normalize import build_transcript

LANGUAGE = "it"


def run(ctx: StepContext) -> StepResult:
    ws = ctx.workspace
    source = SourceInfo.load(ws.source)
    extract_audio(Path(source.path), ws.audio)
    raw = registry.transcriber(ctx.settings).transcribe(ws.audio, LANGUAGE)
    transcript = build_transcript(raw)
    if not transcript.words:
        raise StepFailed("transcribe", f"il provider '{raw.provider}' non ha restituito parole.")
    transcript.save(ws.transcript)
    details = {
        "provider": raw.provider, "audio_minutes": round(raw.duration / 60, 2),
        "words": len(transcript.words), "sentences": len(transcript.sentences),
    }  # fmt: skip
    return StepResult(cost_usd=raw.cost_usd, details=details)
