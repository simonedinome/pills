"""`segments.json` (schema in SPEC-segment)."""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, Field

from pillole.core.artifacts import Artifact
from pillole.core.config import SegmentType

SEGMENT_TYPES: tuple[str, ...] = ("intro", "qa", "tutorial", "concetti", "altro")


class SegmentDraft(BaseModel):
    """One segment as proposed by the LLM, before validation."""

    start_sentence_id: int
    end_sentence_id: int
    type: str
    title_it: str
    title_en: str
    description_it: str
    description_en: str
    tags_it: list[str]
    tags_en: list[str]


class Segment(BaseModel):
    id: int
    type: SegmentType
    start_sentence_id: int
    end_sentence_id: int
    start: float
    end: float
    pillola: int | None
    title_it: str
    title_en: str
    description_it: str
    description_en: str
    tags_it: list[str]
    tags_en: list[str]

    @property
    def duration(self) -> float:
        return self.end - self.start


class Segments(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    provider: str
    model: str
    segments: list[Segment] = Field(default_factory=list)

    @property
    def pillole(self) -> list[Segment]:
        return [s for s in self.segments if s.pillola is not None]
