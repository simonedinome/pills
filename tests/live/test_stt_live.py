"""Opt-in tests against real STT APIs: `uv run pytest -m live`.

Needs PILLOLE_LIVE_AUDIO (a short Italian speech file, any ffmpeg-readable format)
and the provider keys in the environment or .env. Each run costs money.
"""

import os
from pathlib import Path

import pytest

from pillole.core import registry
from pillole.core.config import Secrets, Settings
from pillole.transcribe.audio import extract_audio
from pillole.transcribe.model import invariant_violations
from pillole.transcribe.normalize import build_transcript

pytestmark = pytest.mark.live

KEYS = {"azure": "azure_speech_key", "elevenlabs": "elevenlabs_api_key", "gemini": "gemini_api_key"}


@pytest.mark.parametrize("provider", sorted(KEYS))
def test_live_transcription(provider: str, tmp_path: Path) -> None:
    source = os.environ.get("PILLOLE_LIVE_AUDIO")
    if not source:
        pytest.skip("PILLOLE_LIVE_AUDIO not set")
    secrets = Secrets()
    if getattr(secrets, KEYS[provider]) is None:
        pytest.skip(f"no key for {provider}")
    audio = extract_audio(Path(source), tmp_path / "audio.flac")
    settings = Settings.load(overrides={"providers": {"stt": provider}})
    raw = registry.transcriber(settings, secrets).transcribe(audio, "it")
    transcript = build_transcript(raw)
    assert transcript.words, "no words returned"
    assert invariant_violations(transcript) == []
