"""Azure AI Speech providers.

STT uses the fast transcription REST API (`transcriptions:transcribe`, api-version 2025-10-15),
whose request/response shapes are taken from the official `azure-ai-transcription` SDK models.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pillole.core.config import ConfigError, Secrets, Settings
from pillole.core.protocols import Transcription, Word
from pillole.core.registry import register
from pillole.core.usage import add as usage_add
from pillole.providers._http import post_file

log = logging.getLogger(__name__)

API_VERSION = "2025-10-15"
MAX_AUDIO_BYTES = 250 * 1024 * 1024
MAX_AUDIO_SECONDS = 2 * 3600
TIMEOUT_SECONDS = 900.0


@register("stt", "azure")
class AzureTranscriber:
    name = "azure"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._key = secrets.require("azure_speech_key")
        self._region = settings.azure.region
        self._locale = settings.azure.stt_locale
        self._price_per_hour = settings.prezzi.azure.stt_per_ora_audio

    @property
    def url(self) -> str:
        return (
            f"https://{self._region}.api.cognitive.microsoft.com/speechtotext/"
            f"transcriptions:transcribe?api-version={API_VERSION}"
        )

    def transcribe(self, audio: Path, language: str) -> Transcription:
        size = audio.stat().st_size
        if size >= MAX_AUDIO_BYTES:
            raise ConfigError(
                f"Audio di {size / 2**20:.0f} MB: Azure fast transcription accetta meno di 250 MB."
            )
        raw = post_file(
            self.url,
            step="transcribe",
            provider=self.name,
            headers={"Ocp-Apim-Subscription-Key": self._key},
            file_field="audio",
            path=audio,
            mime="audio/flac",
            data={"definition": json.dumps({"locales": [self._locale]})},
            timeout=TIMEOUT_SECONDS,
        )
        result = normalize_azure(raw, language)
        cost = result.duration / 3600 * self._price_per_hour
        usage_add("stt_calls")
        usage_add("stt_audio_seconds", result.duration)
        usage_add("cost_usd", cost)
        return result.model_copy(update={"cost_usd": cost})


def normalize_azure(raw: dict[str, Any], language: str) -> Transcription:
    """Fast transcription response → provider-neutral words (seconds)."""
    duration = raw.get("durationMilliseconds", 0) / 1000
    words: list[Word] = []
    interpolated = 0
    for phrase in raw.get("phrases", []):
        if phrase.get("words"):
            for w in phrase["words"]:
                start = w["offsetMilliseconds"] / 1000
                words.append(
                    Word(text=w["text"], start=start, end=start + w["durationMilliseconds"] / 1000)
                )
        else:
            interpolated += 1
            words.extend(_interpolate(phrase))
    if interpolated:
        log.warning("azure: %d frasi senza timestamp a parola, tempi interpolati", interpolated)
    if duration > MAX_AUDIO_SECONDS:
        log.warning("azure: audio di %.0f s oltre il limite documentato di 2 h", duration)
    return Transcription(
        provider="azure",
        language=language,
        duration=duration,
        words=words,
    )


def _interpolate(phrase: dict[str, Any]) -> list[Word]:
    """Spread a phrase's duration over its tokens in proportion to their length."""
    tokens = str(phrase.get("text", "")).split()
    if not tokens:
        return []
    start = phrase["offsetMilliseconds"] / 1000
    span = phrase["durationMilliseconds"] / 1000
    total = sum(len(t) for t in tokens)
    words, cursor = [], start
    for token in tokens:
        length = span * len(token) / total
        words.append(Word(text=token, start=cursor, end=cursor + length))
        cursor += length
    return words
