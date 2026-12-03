"""Hear several TTS voices on the same English text before choosing one (`pillole voci`)."""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pillole.core import registry
from pillole.core.config import Secrets, Settings
from pillole.core.retry import ProviderError
from pillole.core.steps import StepFailed
from pillole.dub.synth import trim_to_clip, wav_seconds
from pillole.dub.timing import Timeline

log = logging.getLogger(__name__)

DEFAULT_VOICES = ("Kore", "Charon", "Puck", "Aoede", "Fenrir", "Leda")
FALLBACK_TEXT = (
    "Welcome. In this short video we will see how to open the reports "
    "and how to read the main figures."
)


@dataclass(frozen=True)
class VoiceSample:
    voice: str
    path: Path | None
    duration: float | None
    error: str | None = None


def sample_text(timeline_path: Path, sentences: int = 2) -> str:
    """The first English sentences of the webinar's dub, or a neutral fallback."""
    if timeline_path.exists():
        for pill in Timeline.load(timeline_path).pills:
            texts = [i.text_en for i in pill.items[:sentences] if i.text_en.strip()]
            if texts:
                return " ".join(texts)
    return FALLBACK_TEXT


def compare_voices(
    settings: Settings,
    voices: list[str],
    text: str,
    out_dir: Path,
    secrets: Secrets | None = None,
) -> list[VoiceSample]:
    """One trimmed WAV per voice in `out_dir`; a voice the provider rejects is reported."""
    out_dir.mkdir(parents=True, exist_ok=True)
    samples = []
    for voice in voices:
        voiced = settings.model_copy(
            update={"gemini": settings.gemini.model_copy(update={"tts_voice": voice})}
        )
        target = out_dir / f"{voice}.wav"
        try:
            synth = registry.synthesizer(voiced, secrets)
            with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
                raw = Path(tmp) / "raw.wav"
                synth.synthesize(text, raw)
                trim_to_clip(raw, target)
        except (ProviderError, StepFailed) as exc:
            log.warning("voci: %s non disponibile", voice)
            samples.append(VoiceSample(voice, None, None, str(exc)))
            continue
        samples.append(VoiceSample(voice, target, wav_seconds(target)))
    return samples
