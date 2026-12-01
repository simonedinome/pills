"""`transcript.json` (schema in SPEC-transcribe)."""

from __future__ import annotations

from typing import ClassVar, Self

from pydantic import BaseModel, Field, model_validator

from pillole.core.artifacts import Artifact

# Tolerance for float noise when comparing provider timestamps (seconds).
EPS = 1e-6


class TranscriptWord(BaseModel):
    id: int
    text: str
    start: float = Field(ge=0)
    end: float = Field(ge=0)


class Sentence(BaseModel):
    id: int
    text: str
    start: float
    end: float
    word_ids: list[int] = Field(min_length=1)


class Transcript(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    provider: str
    language: str
    duration: float = Field(ge=0)
    words: list[TranscriptWord]
    sentences: list[Sentence]

    @model_validator(mode="after")
    def _invariants(self) -> Self:
        problems = invariant_violations(self)
        if problems:
            raise ValueError("; ".join(problems[:5]))
        return self


def invariant_violations(t: Transcript) -> list[str]:
    """SPEC-transcribe criterion 2: chronological, non-overlapping words; sentences cover words."""
    problems: list[str] = []
    prev_end = 0.0
    for i, w in enumerate(t.words):
        if w.id != i:
            problems.append(f"word {i}: id {w.id}")
        if w.end < w.start - EPS:
            problems.append(f"word {i}: end < start")
        if w.start < prev_end - EPS:
            problems.append(f"word {i}: overlaps previous word")
        prev_end = w.end
    expected = 0
    for j, s in enumerate(t.sentences):
        if s.id != j:
            problems.append(f"sentence {j}: id {s.id}")
        if s.word_ids != list(range(expected, expected + len(s.word_ids))):
            problems.append(f"sentence {j}: word_ids not contiguous from {expected}")
            break
        first, last = t.words[s.word_ids[0]], t.words[s.word_ids[-1]]
        if abs(s.start - first.start) > EPS or abs(s.end - last.end) > EPS:
            problems.append(f"sentence {j}: bounds differ from its words")
        expected += len(s.word_ids)
    if expected != len(t.words):
        problems.append(f"sentences cover {expected} of {len(t.words)} words")
    return problems
