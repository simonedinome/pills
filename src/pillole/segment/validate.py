"""Deterministic checks on LLM-proposed segments. Messages are Italian: they go back to the LLM."""

from __future__ import annotations

from pillole.core.config import SegmentSettings
from pillole.segment.model import SEGMENT_TYPES, SegmentDraft
from pillole.transcribe.model import Transcript

MAX_TITLE = 80
MAX_DESCRIPTION = 300
MIN_TAGS, MAX_TAGS = 3, 8


def span(draft: SegmentDraft, transcript: Transcript) -> float:
    return (
        transcript.sentences[draft.end_sentence_id].end
        - transcript.sentences[draft.start_sentence_id].start
    )


def violations(
    drafts: list[SegmentDraft], transcript: Transcript, settings: SegmentSettings
) -> list[str]:
    """Everything that makes the proposal unusable (empty list = valid)."""
    problems: list[str] = []
    last = len(transcript.sentences) - 1
    if not drafts:
        return ["nessun segmento: servono segmenti che coprano le frasi da 0 a " + str(last)]
    expected = 0
    for n, d in enumerate(drafts, start=1):
        where = f"segmento {n} (frasi {d.start_sentence_id}-{d.end_sentence_id})"
        if not (0 <= d.start_sentence_id <= last and 0 <= d.end_sentence_id <= last):
            problems.append(f"{where}: id di frase inesistente (le frasi vanno da 0 a {last})")
            continue
        if d.end_sentence_id < d.start_sentence_id:
            problems.append(f"{where}: la fine precede l'inizio")
            continue
        if d.start_sentence_id > expected:
            problems.append(
                f"{where}: buco, le frasi {expected}-{d.start_sentence_id - 1} non sono coperte"
            )
        elif d.start_sentence_id < expected:
            problems.append(
                f"{where}: si sovrappone al segmento precedente (deve iniziare da {expected})"
            )
        expected = d.end_sentence_id + 1
        problems.extend(_content(d, where, transcript, settings))
    if expected <= last:
        problems.append(f"le frasi {expected}-{last} finali non sono coperte da nessun segmento")
    return problems


def _content(
    d: SegmentDraft, where: str, transcript: Transcript, settings: SegmentSettings
) -> list[str]:
    problems: list[str] = []
    if d.type not in SEGMENT_TYPES:
        problems.append(f"{where}: tipo '{d.type}' non valido (usa {', '.join(SEGMENT_TYPES)})")
    elif d.type in settings.include_types:
        seconds = span(d, transcript)
        if seconds < settings.min_seconds:
            problems.append(
                f"{where}: '{d.type}' dura {seconds:.0f} s, meno del minimo di "
                f"{settings.min_seconds:.0f} s: uniscilo a un segmento vicino o cambia tipo"
            )
        if seconds > settings.hard_max_seconds:
            problems.append(
                f"{where}: '{d.type}' dura {seconds:.0f} s, più del massimo di "
                f"{settings.hard_max_seconds:.0f} s: dividilo per sotto-argomento"
            )
    for lang in ("it", "en"):
        title, desc = getattr(d, f"title_{lang}"), getattr(d, f"description_{lang}")
        tags: list[str] = getattr(d, f"tags_{lang}")
        if not title.strip() or len(title) > MAX_TITLE:
            problems.append(f"{where}: title_{lang} vuoto o oltre {MAX_TITLE} caratteri")
        if not desc.strip() or len(desc) > MAX_DESCRIPTION:
            problems.append(
                f"{where}: description_{lang} vuota o oltre {MAX_DESCRIPTION} caratteri"
            )
        if not MIN_TAGS <= len([t for t in tags if t.strip()]) <= MAX_TAGS:
            problems.append(f"{where}: tags_{lang} deve avere da {MIN_TAGS} a {MAX_TAGS} tag")
    return problems


def warnings(
    drafts: list[SegmentDraft], transcript: Transcript, settings: SegmentSettings
) -> list[str]:
    """Acceptable but worth logging: exported segments longer than the target length."""
    return [
        f"segmento {n} ('{d.type}') dura {span(d, transcript):.0f} s, "
        f"oltre l'obiettivo di {settings.target_max_seconds:.0f} s"
        for n, d in enumerate(drafts, start=1)
        if d.type in settings.include_types and span(d, transcript) > settings.target_max_seconds
    ]
