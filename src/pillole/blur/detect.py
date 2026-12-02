"""PII detection on OCR lines: deterministic regexes first, then a classifier for names/addresses.

Every distinct line text is classified once per run (and cached across runs); hits are mapped
back onto every frame where the line appears. Logs carry counts and categories only, never text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pillole.blur.ocr import OcrFrame
from pillole.core.artifacts import atomic_write_json
from pillole.core.protocols import PiiClassifier, PiiHit

log = logging.getLogger(__name__)

BATCH_SIZE = 150
WHOLE_LINE_FRACTION = 0.7
CACHE_VERSION = 1

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BOOKING_LONG = re.compile(r"(?<![\d-])\d-\d{4}-\d{11}(?![\d-])")
CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
REWARDS = re.compile(r"(?<![\d-])\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}(?![\d-])")
PHONE = re.compile(r"(?<![\w+])\+?\d[\d .-]{6,16}\d(?![\w])")
CARD_WORDS = re.compile(r"\b(carta|card|visa|mastercard|amex|maestro|cc)\b", re.IGNORECASE)
BOOKING_BARE = re.compile(r"(?<![\d-])\d{9,11}(?![\d-])")


@dataclass(frozen=True)
class Span:
    category: str
    start: int
    end: int


@dataclass(frozen=True)
class Detection:
    t: float
    category: str
    text: str
    box: tuple[int, int, int, int]


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def regex_spans(text: str) -> list[Span]:
    """Deterministic hits, highest priority first; later patterns never overlap earlier ones."""
    found: list[Span] = []

    def add(category: str, m: re.Match[str]) -> None:
        if not any(m.start() < s.end and s.start < m.end() for s in found):
            found.append(Span(category, m.start(), m.end()))

    for m in EMAIL.finditer(text):
        add("email", m)
    for m in BOOKING_LONG.finditer(text):
        add("booking_number", m)
    card_context = bool(CARD_WORDS.search(text))
    for m in CARD.finditer(text):
        digits = _digits(m.group())
        if luhn(digits) and (len(digits) != 16 or card_context):
            add("card_number", m)
    for m in REWARDS.finditer(text):
        add("rewards_number", m)
    for m in PHONE.finditer(text):
        digits = _digits(m.group())
        if 8 <= len(digits) <= 13 and (m.group().startswith("+") or digits[0] in "03"):
            add("phone", m)
    for m in BOOKING_BARE.finditer(text):
        add("booking_number", m)
    return found


def sub_box(box: tuple[int, int, int, int], text: str, span: Span) -> tuple[int, int, int, int]:
    """Horizontal slice of the line box for `span`, one character wider on each side."""
    x1, y1, x2, y2 = box
    n = max(len(text), 1)
    if (span.end - span.start) / n > WHOLE_LINE_FRACTION:
        return box
    char = (x2 - x1) / n
    left = max(x1, int(x1 + char * (span.start - 1)))
    right = min(x2, int(round(x1 + char * (span.end + 1))))
    return left, y1, right, y2


def _locate(text: str, hit: PiiHit) -> Span:
    pos = text.lower().find(hit.text.lower()) if hit.text else -1
    if pos < 0:
        return Span(hit.category, 0, len(text))
    return Span(hit.category, pos, pos + len(hit.text))


class ClassifyCache:
    """Classifier answers per line text, valid only for the same classifier and keep list."""

    def __init__(self, path: Path | None, context: str) -> None:
        self.path, self.context = path, context
        self.entries: dict[str, list[dict[str, str]]] = {}
        if path and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") == CACHE_VERSION and data.get("context") == context:
                self.entries = data["entries"]

    def save(self) -> None:
        if self.path:
            payload = {"version": CACHE_VERSION, "context": self.context, "entries": self.entries}
            atomic_write_json(self.path, payload)


def classify_lines(
    texts: list[str], classifier: PiiClassifier, keep: list[str], cache: ClassifyCache
) -> dict[str, list[PiiHit]]:
    todo = [t for t in texts if t not in cache.entries]
    for i in range(0, len(todo), BATCH_SIZE):
        batch = todo[i : i + BATCH_SIZE]
        hits = classifier.classify(batch, keep)
        for t in batch:
            cache.entries[t] = []
        for h in hits:
            if 0 <= h.line < len(batch):
                cache.entries[batch[h.line]].append({"category": h.category, "text": h.text})
    cache.save()
    log.info("blur: %d righe distinte, %d nuove classificate", len(texts), len(todo))
    return {
        t: [PiiHit(line=0, category=e["category"], text=e["text"]) for e in cache.entries[t]]
        for t in texts
    }


def _kept(fragment: str, keep: list[str]) -> bool:
    f = fragment.lower().strip()
    return any(k and (k.lower() in f or f in k.lower()) for k in keep)


def line_spans(
    texts: list[str],
    classifier: PiiClassifier | None,
    keep: list[str],
    categories: Iterable[str],
    cache: ClassifyCache,
) -> dict[str, list[Span]]:
    """Final spans per distinct line text: regex + classifier, enabled categories, keep removed."""
    allowed = set(categories)
    llm = classify_lines(texts, classifier, keep, cache) if classifier else {}
    result: dict[str, list[Span]] = {}
    for text in texts:
        spans = regex_spans(text)
        for hit in llm.get(text, []):
            span = _locate(text, hit)
            if not any(span.start < s.end and s.start < span.end for s in spans):
                spans.append(span)
        result[text] = [
            s for s in spans
            if s.category in allowed and not _kept(text[s.start : s.end], keep)
        ]  # fmt: skip
    return result


def detect(
    frames: list[OcrFrame],
    classifier: PiiClassifier | None,
    keep: list[str],
    categories: Iterable[str],
    cache: ClassifyCache,
) -> list[Detection]:
    texts = sorted({line.text for f in frames for line in f.lines})
    spans = line_spans(texts, classifier, keep, categories, cache)
    detections = [
        Detection(f.t, s.category, line.text[s.start : s.end], sub_box(line.box, line.text, s))
        for f in frames
        for line in f.lines
        for s in spans[line.text]
    ]
    by_cat: dict[str, int] = {}
    for d in detections:
        by_cat[d.category] = by_cat.get(d.category, 0) + 1
    log.info("blur: %d rilevamenti in %d frame %s", len(detections), len(frames), by_cat)
    return detections


def cache_context(classifier: PiiClassifier | None, keep: list[str], model: str) -> str:
    raw = json.dumps([classifier.name if classifier else None, model, sorted(keep)])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
