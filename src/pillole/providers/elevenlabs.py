"""ElevenLabs providers.

STT uses `POST /v1/speech-to-text` (Scribe); field names follow the official `elevenlabs` SDK.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pillole.core.config import Secrets, Settings
from pillole.core.protocols import Transcription, Word
from pillole.core.registry import register
from pillole.core.usage import add as usage_add
from pillole.providers._http import post_file

STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
TIMEOUT_SECONDS = 900.0


@register("stt", "elevenlabs")
class ElevenLabsTranscriber:
    name = "elevenlabs"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._key = secrets.require("elevenlabs_api_key")
        self._model = settings.elevenlabs.stt_model
        self._price_per_hour = settings.prezzi.elevenlabs.stt_per_ora_audio

    def transcribe(self, audio: Path, language: str) -> Transcription:
        raw = post_file(
            STT_URL,
            step="transcribe",
            provider=self.name,
            headers={"xi-api-key": self._key},
            file_field="file",
            path=audio,
            mime="audio/flac",
            data={
                "model_id": self._model,
                "language_code": language,
                "timestamps_granularity": "word",
                "tag_audio_events": "false",
                "diarize": "false",
            },
            timeout=TIMEOUT_SECONDS,
        )
        result = normalize_elevenlabs(raw, language)
        cost = result.duration / 3600 * self._price_per_hour
        usage_add("stt_calls")
        usage_add("stt_audio_seconds", result.duration)
        usage_add("cost_usd", cost)
        return result.model_copy(update={"cost_usd": cost})


def normalize_elevenlabs(raw: dict[str, Any], language: str) -> Transcription:
    """Scribe response → provider-neutral words. Spacing and audio events are dropped."""
    words = [
        Word(text=w["text"], start=w["start"], end=w["end"])
        for w in raw.get("words", [])
        if w.get("type", "word") == "word" and w.get("start") is not None
    ]
    duration = float(raw.get("audio_duration_secs") or (words[-1].end if words else 0.0))
    return Transcription(
        provider="elevenlabs",
        language=language,
        duration=duration,
        words=words,
    )
