"""LLM segmentation: prompt → JSON → validation → repair loop (SPEC-segment)."""

from __future__ import annotations

import json
import logging
from importlib import resources
from typing import Any

from pydantic import ValidationError

from pillole.core.config import SegmentSettings
from pillole.core.protocols import Llm
from pillole.core.steps import StepFailed
from pillole.segment.model import SEGMENT_TYPES, Segment, SegmentDraft, Segments
from pillole.segment.validate import violations, warnings
from pillole.transcribe.model import Transcript

log = logging.getLogger(__name__)

MAX_REPAIRS = 2

_STR = {"type": "string"}
_TAGS = {"type": "array", "items": _STR}
JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_sentence_id": {"type": "integer"},
                    "end_sentence_id": {"type": "integer"},
                    "type": {"type": "string", "enum": list(SEGMENT_TYPES)},
                    "title_it": _STR,
                    "title_en": _STR,
                    "description_it": _STR,
                    "description_en": _STR,
                    "tags_it": _TAGS,
                    "tags_en": _TAGS,
                },
                "required": [
                    "start_sentence_id",
                    "end_sentence_id",
                    "type",
                    "title_it",
                    "title_en",
                    "description_it",
                    "description_en",
                    "tags_it",
                    "tags_en",
                ],  # fmt: skip
            },
        }
    },
    "required": ["segments"],
}


def system_prompt() -> str:
    return resources.files("pillole.segment.prompts").joinpath("system_it.md").read_text("utf-8")


def _clock(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


def build_prompt(transcript: Transcript, settings: SegmentSettings) -> str:
    lines = [f"[{s.id}] {_clock(s.start)} {s.text}" for s in transcript.sentences]
    return (
        f"Durata del webinar: {_clock(transcript.duration)}. "
        f"Frasi da 0 a {len(transcript.sentences) - 1}.\n"
        f"Tipi esportati come video: {', '.join(settings.include_types)}. "
        f"Ogni segmento di questi tipi deve durare tra {settings.min_seconds:.0f} e "
        f"{settings.hard_max_seconds:.0f} secondi, idealmente non oltre "
        f"{settings.target_max_seconds:.0f}. Gli altri tipi non hanno limiti di durata.\n\n"
        "Trascrizione:\n" + "\n".join(lines)
    )


def repair_prompt(base: str, answer: str, problems: list[str]) -> str:
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, start=1))
    return (
        f"{base}\n\nLa tua risposta precedente:\n{answer}\n\n"
        "Non è valida. Correggi questi problemi e restituisci di nuovo tutti i segmenti:\n"
        f"{numbered}"
    )


def parse(text: str) -> tuple[list[SegmentDraft], list[str]]:
    try:
        data = json.loads(text)
        return [SegmentDraft.model_validate(d) for d in data["segments"]], []
    except (ValueError, KeyError, TypeError, ValidationError) as exc:
        return [], [f"JSON non conforme allo schema: {str(exc).splitlines()[0]}"]


def segment(transcript: Transcript, settings: SegmentSettings, llm: Llm) -> tuple[Segments, float]:
    """Return validated segments and the total LLM cost; raise StepFailed after MAX_REPAIRS."""
    if not transcript.sentences:
        raise StepFailed("segment", "la trascrizione non contiene frasi.")
    base = build_prompt(transcript, settings)
    prompt, cost = base, 0.0
    problems: list[str] = []
    for attempt in range(MAX_REPAIRS + 1):
        response = llm.complete(prompt, system=system_prompt(), json_schema=JSON_SCHEMA)
        cost += response.cost_usd
        drafts, problems = parse(response.text)
        if not problems:
            problems = violations(drafts, transcript, settings)
        if not problems:
            for w in warnings(drafts, transcript, settings):
                log.warning("segment: %s", w)
            return _build(drafts, transcript, settings, llm), cost
        log.warning("segment: tentativo %d non valido (%d problemi)", attempt + 1, len(problems))
        prompt = repair_prompt(base, response.text, problems)
    listed = "; ".join(problems[:10])
    raise StepFailed(
        "segment", f"segmentazione non valida dopo {MAX_REPAIRS + 1} tentativi: {listed}"
    )


def _build(
    drafts: list[SegmentDraft], transcript: Transcript, settings: SegmentSettings, llm: Llm
) -> Segments:
    segments, pillola = [], 0
    for n, d in enumerate(drafts, start=1):
        exported = d.type in settings.include_types
        pillola += exported
        segments.append(
            Segment(
                id=n,
                type=d.type,
                start_sentence_id=d.start_sentence_id,
                end_sentence_id=d.end_sentence_id,
                start=transcript.sentences[d.start_sentence_id].start,
                end=transcript.sentences[d.end_sentence_id].end,
                pillola=pillola if exported else None,
                title_it=d.title_it.strip(),
                title_en=d.title_en.strip(),
                description_it=d.description_it.strip(),
                description_en=d.description_en.strip(),
                tags_it=[t.strip().lower() for t in d.tags_it if t.strip()],
                tags_en=[t.strip().lower() for t in d.tags_en if t.strip()],
            )
        )
    model = str(getattr(llm, "model", llm.name))
    return Segments(provider=llm.name, model=model, segments=segments)
