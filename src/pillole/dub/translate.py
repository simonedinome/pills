"""Sentence-by-sentence IT → EN translation of one pill (SPEC-dub step 1)."""

from __future__ import annotations

import json
import logging
import re
from importlib import resources
from typing import Any

from pydantic import BaseModel, ValidationError

from pillole.core.protocols import Llm
from pillole.core.steps import StepFailed
from pillole.transcribe.model import Sentence

log = logging.getLogger(__name__)

MAX_REPAIRS = 2
MAX_SCREEN_LABELS = 150

KEEP_RULE = (
    "lasciale in italiano, tra virgolette doppie, esattamente come sono scritte a schermo; "
    "la prima volta che compaiono aggiungi la traduzione inglese tra parentesi, es. "
    'click "Prenotazioni" (Bookings). Le etichette note sono: {labels}.'
)
TRANSLATE_RULE = "traducile in inglese come il resto del testo."

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "text_en": {"type": "string"}},
                "required": ["id", "text_en"],
            },
        }
    },
    "required": ["sentences"],
}


class Translated(BaseModel):
    id: int
    text_en: str


def system_prompt(labels: list[str], keep_labels: bool) -> str:
    template = resources.files("pillole.dub.prompts").joinpath("translate_it.md").read_text("utf-8")
    shown = ", ".join(f'"{label}"' for label in labels) or "(nessuna fornita)"
    rule = KEEP_RULE.format(labels=shown) if keep_labels else TRANSLATE_RULE
    return template.replace("{ui_rule}", rule)


def _contains(text: str, label: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(label)}(?!\w)", text, re.IGNORECASE) is not None


def violations(
    sentences: list[Sentence], answer: list[Translated], glossary: list[str], keep_labels: bool
) -> list[str]:
    problems: list[str] = []
    expected = [s.id for s in sentences]
    got = [t.id for t in answer]
    if got != expected:
        missing = sorted(set(expected) - set(got))
        extra = sorted(set(got) - set(expected))
        if missing:
            problems.append(f"mancano le frasi con id {missing}")
        if extra:
            problems.append(f"id non richiesti: {extra}")
        if not missing and not extra:
            problems.append("le frasi devono restare nell'ordine originale")
    by_id = {t.id: t.text_en for t in answer}
    for s in sentences:
        en = by_id.get(s.id, "")
        if s.id in by_id and not en.strip():
            problems.append(f"frase {s.id}: traduzione vuota")
        if keep_labels and en:
            for label in glossary:
                if _contains(s.text, label) and not _contains(en, label):
                    problems.append(
                        f'frase {s.id}: l\'etichetta "{label}" deve restare in italiano'
                    )
    return problems


def _parse(text: str) -> tuple[list[Translated], list[str]]:
    try:
        data = json.loads(text)
        return [Translated.model_validate(x) for x in data["sentences"]], []
    except (ValueError, KeyError, TypeError, ValidationError) as exc:
        return [], [f"JSON non conforme allo schema: {str(exc).splitlines()[0]}"]


def translate(
    sentences: list[Sentence],
    llm: Llm,
    *,
    glossary: list[str],
    screen_labels: list[str],
    keep_labels: bool,
) -> tuple[dict[int, str], float]:
    """English text per sentence id, plus the LLM cost; StepFailed after MAX_REPAIRS."""
    labels = list(dict.fromkeys(glossary + screen_labels[:MAX_SCREEN_LABELS]))
    system = system_prompt(labels, keep_labels)
    base = "Frasi:\n" + "\n".join(f"[{s.id}] {s.text}" for s in sentences)
    prompt, cost = base, 0.0
    problems: list[str] = []
    for attempt in range(MAX_REPAIRS + 1):
        response = llm.complete(prompt, system=system, json_schema=SCHEMA)
        cost += response.cost_usd
        answer, problems = _parse(response.text)
        if not problems:
            problems = violations(sentences, answer, glossary, keep_labels)
        if not problems:
            return {t.id: t.text_en.strip() for t in answer}, cost
        log.warning("dub: traduzione non valida al tentativo %d (%d problemi)",
                    attempt + 1, len(problems))  # fmt: skip
        numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, start=1))
        prompt = (f"{base}\n\nLa tua risposta precedente:\n{response.text}\n\n"
                  f"Non è valida. Correggi e restituisci tutte le frasi:\n{numbered}")  # fmt: skip
    raise StepFailed("dub", f"traduzione non valida dopo {MAX_REPAIRS + 1} tentativi: "
                            + "; ".join(problems[:10]))  # fmt: skip


def screen_labels(
    lines_by_time: list[tuple[float, list[str]]], start: float, end: float
) -> list[str]:
    """Short on-screen texts (menu items, buttons) seen in [start, end), most frequent first."""
    counts: dict[str, int] = {}
    for t, lines in lines_by_time:
        if not start <= t < end:
            continue
        for text in lines:
            words = text.split()
            if 1 <= len(words) <= 4 and not re.search(r"[\d@€$:/]", text) and len(text) >= 3:
                counts[text] = counts.get(text, 0) + 1
    return sorted(counts, key=lambda k: -counts[k])
