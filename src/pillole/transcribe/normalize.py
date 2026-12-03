"""Provider words → `Transcript`: clean timings and build sentences."""

from __future__ import annotations

import re

from pillole.core.protocols import Transcription, Word
from pillole.transcribe.model import Sentence, Transcript, TranscriptWord

PAUSE_SECONDS = 0.8
MIN_PAUSE_PIECE_SECONDS = 1.5
MAX_SENTENCE_SECONDS = 30.0

_SENTENCE_END = re.compile(r"[.!?…]+[\"'»”’)\]]*$")
_ABBREVIATIONS = frozenset(
    {
        "dott.", "dott.ssa", "sig.", "sig.ra", "sigg.", "ing.", "avv.", "prof.", "es.", "ecc.",
        "etc.", "pag.", "pagg.", "n.", "nr.", "tel.", "art.", "cap.", "vol.", "fig.", "cfr.",
        "p.es.", "ca.", "min.", "max.", "sec.",
    }
)  # fmt: skip


def clean_words(words: list[Word], duration: float) -> list[Word]:
    """Drop empty tokens, sort, clamp to [0, duration] and remove overlaps."""
    items = sorted(
        (w.model_copy(update={"text": w.text.strip()}) for w in words if w.text.strip()),
        key=lambda w: (w.start, w.end),
    )
    limit = duration if duration > 0 else float("inf")
    cleaned: list[Word] = []
    prev_end = 0.0
    for w in items:
        start = min(max(w.start, prev_end), limit)
        end = min(max(w.end, start), limit)
        cleaned.append(Word(text=w.text, start=start, end=end))
        prev_end = end
    return cleaned


def _ends_sentence(text: str) -> bool:
    return bool(_SENTENCE_END.search(text)) and text.lower() not in _ABBREVIATIONS


def split_sentences(words: list[Word], pause: float = PAUSE_SECONDS) -> list[list[int]]:
    """Group word indices into sentences.

    Break after end punctuation, or on a pause > `pause` when both resulting pieces last at
    least MIN_PAUSE_PIECE_SECONDS; shorter pause fragments ("e") merge into their neighbour.
    """
    groups: list[list[int]] = []
    by_pause: list[bool] = []  # by_pause[k]: groups[k] and groups[k + 1] were split on a pause
    current: list[int] = []
    for i, w in enumerate(words):
        current.append(i)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or _ends_sentence(w.text) or nxt.start - w.end > pause:
            groups.append(current)
            current = []
            if nxt is not None:
                by_pause.append(not _ends_sentence(w.text))
    groups = _merge_short_pause_pieces(words, groups, by_pause)
    result: list[list[int]] = []
    for group in groups:
        result.extend(_split_long(words, group))
    return result


def _merge_short_pause_pieces(
    words: list[Word], groups: list[list[int]], by_pause: list[bool]
) -> list[list[int]]:
    def span(group: list[int]) -> float:
        return words[group[-1]].end - words[group[0]].start

    merged = True
    while merged:
        merged = False
        for k, is_pause in enumerate(by_pause):
            short = min(span(groups[k]), span(groups[k + 1])) < MIN_PAUSE_PIECE_SECONDS
            if is_pause and short:
                groups[k : k + 2] = [groups[k] + groups[k + 1]]
                del by_pause[k]
                merged = True
                break
    return groups


def _split_long(words: list[Word], group: list[int]) -> list[list[int]]:
    """Split an over-long sentence at its largest internal gap, recursively."""
    if len(group) < 2 or words[group[-1]].end - words[group[0]].start <= MAX_SENTENCE_SECONDS:
        return [group]
    pairs = zip(group, group[1:], strict=False)
    gaps = [(words[b].start - words[a].end, k) for k, (a, b) in enumerate(pairs)]
    _, k = max(gaps)
    return _split_long(words, group[: k + 1]) + _split_long(words, group[k + 1 :])


def build_transcript(raw: Transcription) -> Transcript:
    words = clean_words(raw.words, raw.duration)
    duration = max(raw.duration, words[-1].end if words else 0.0)
    t_words = [
        TranscriptWord(id=i, text=w.text, start=w.start, end=w.end) for i, w in enumerate(words)
    ]
    sentences = [
        Sentence(
            id=j,
            text=" ".join(words[i].text for i in ids),
            start=words[ids[0]].start,
            end=words[ids[-1]].end,
            word_ids=ids,
        )
        for j, ids in enumerate(split_sentences(words))
    ]
    return Transcript(
        provider=raw.provider,
        language=raw.language,
        duration=duration,
        words=t_words,
        sentences=sentences,
    )
