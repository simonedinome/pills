"""Offline providers that replay fixtures, for tests and dry runs. Selected with name `fake`."""

from __future__ import annotations

import json
import wave
from pathlib import Path
from typing import Any

import numpy as np

from pillole.core.config import ConfigError, Secrets, Settings
from pillole.core.protocols import LlmResponse, Synthesis, Transcription, Word
from pillole.core.registry import register
from pillole.core.usage import add as usage_add

SAMPLE_RATE = 16_000


@register("stt", "fake")
class FakeTranscriber:
    name = "fake"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._fixture = settings.fake.transcript

    def transcribe(self, audio: Path, language: str) -> Transcription:
        if self._fixture is None:
            raise ConfigError("Provider STT 'fake': imposta fake.transcript nel config.")
        data = json.loads(self._fixture.read_text(encoding="utf-8"))
        words = [Word.model_validate(w) for w in data["words"]]
        duration = float(data.get("duration", words[-1].end if words else 0.0))
        usage_add("stt_calls")
        usage_add("stt_audio_seconds", duration)
        return Transcription(provider=self.name, language=language, duration=duration, words=words)


@register("llm", "fake")
class FakeLlm:
    """Replays `fake.llm_responses` (a JSON list) in order; records every prompt."""

    name = "fake"
    model = "fake"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        path = settings.fake.llm_responses
        self._responses: list[Any] = (
            json.loads(path.read_text(encoding="utf-8")) if path is not None else []
        )
        self.prompts: list[str] = []

    def complete(
        self, prompt: str, *, system: str | None = None, json_schema: dict[str, Any] | None = None
    ) -> LlmResponse:
        self.prompts.append(prompt)
        if not self._responses:
            raise ConfigError("Provider LLM 'fake': risposte registrate esaurite.")
        item = self._responses.pop(0)
        usage_add("llm_calls")
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return LlmResponse(text=text)


@register("tts", "fake")
class FakeSynthesizer:
    """Writes a quiet 220 Hz tone whose length is proportional to the word count."""

    name = "fake"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._per_word = settings.fake.tts_seconds_per_word

    def synthesize(self, text: str, out: Path) -> Synthesis:
        duration = max(1, len(text.split())) * self._per_word
        frames = round(duration * SAMPLE_RATE)
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            tone = (np.sin(2 * np.pi * 220 * np.arange(frames) / SAMPLE_RATE) * 3000).astype("<i2")
            wav.writeframes(tone.tobytes())
        usage_add("tts_calls")
        usage_add("tts_audio_seconds", frames / SAMPLE_RATE)
        return Synthesis(path=out, duration=frames / SAMPLE_RATE)
