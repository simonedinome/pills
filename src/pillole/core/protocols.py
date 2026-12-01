"""Provider-neutral interfaces and the data they exchange."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class Word(BaseModel):
    text: str
    start: float = Field(ge=0)
    end: float = Field(ge=0)


class Transcription(BaseModel):
    """Words as returned by an STT provider, before sentence building."""

    provider: str
    language: str
    duration: float
    words: list[Word]
    cost_usd: float = 0.0


class LlmResponse(BaseModel):
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class Synthesis(BaseModel):
    path: Path
    duration: float
    cost_usd: float = 0.0


class TextLine(BaseModel):
    """One OCR line: text plus its box [x1, y1, x2, y2] in source pixels."""

    text: str
    box: tuple[int, int, int, int]


class PiiHit(BaseModel):
    line: int
    category: str
    text: str


@runtime_checkable
class Transcriber(Protocol):
    name: str

    def transcribe(self, audio: Path, language: str) -> Transcription: ...


@runtime_checkable
class Synthesizer(Protocol):
    name: str

    def synthesize(self, text: str, out: Path) -> Synthesis: ...


@runtime_checkable
class Llm(Protocol):
    name: str

    def complete(
        self, prompt: str, *, system: str | None = None, json_schema: dict[str, Any] | None = None
    ) -> LlmResponse: ...


@runtime_checkable
class PiiClassifier(Protocol):
    name: str

    def classify(self, lines: list[TextLine], keep_visible: list[str]) -> list[PiiHit]: ...
