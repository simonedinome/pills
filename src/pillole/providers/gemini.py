"""Gemini providers: speech-to-text and text LLM, both on the v1beta API.

STT calls `generate_content` on a transcribe model with
`AudioTranscriptionConfig(word_timestamp=True)`; field names come from the official
`google-genai` SDK. Audio is sent in 10-minute chunks with 5 s of overlap, because word
timestamps are documented as experimental and limited in file length. The chunks are
stitched at the quietest point of each overlap.
"""

from __future__ import annotations

import logging
import re
import tempfile
import wave
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from pillole.core.config import Secrets, Settings
from pillole.core.protocols import LlmResponse, Synthesis, Transcription, Word
from pillole.core.registry import register
from pillole.core.retry import ProviderError, TransientError, retry
from pillole.transcribe.audio import audio_duration, slice_audio

log = logging.getLogger(__name__)

# `audio_transcription_config` is rejected by the v1 endpoint ("Unknown name"); v1beta has it.
API_VERSION = "v1beta"
CHUNK_SECONDS = 600.0
OVERLAP_SECONDS = 5.0
SEAM_TOLERANCE = 0.3
DUPLICATE_WINDOW = 0.3
# List-price estimates for cost tracking only; verify against current Gemini pricing.
ESTIMATED_USD_PER_AUDIO_HOUR = 0.50
ESTIMATED_USD_PER_M_INPUT_TOKENS = 0.30
ESTIMATED_USD_PER_M_OUTPUT_TOKENS = 2.50
LLM_TEMPERATURE = 0.2
ESTIMATED_USD_PER_M_AUDIO_OUTPUT_TOKENS = 10.0
DEFAULT_TTS_VOICE = "Kore"

_OFFSET = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*s?\s*$")


def make_client(secrets: Secrets) -> Any:
    return genai.Client(
        api_key=secrets.require("gemini_api_key"),
        http_options=types.HttpOptions(api_version=API_VERSION),
    )


@register("llm", "gemini")
class GeminiLlm:
    """Text generation; with `json_schema` the model must answer with matching JSON."""

    name = "gemini"

    def __init__(self, settings: Settings, secrets: Secrets, client: Any | None = None) -> None:
        self.model = settings.gemini.llm_model
        self._client: Any = client or make_client(secrets)

    def complete(
        self, prompt: str, *, system: str | None = None, json_schema: dict[str, Any] | None = None
    ) -> LlmResponse:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=LLM_TEMPERATURE,
            response_mime_type="application/json" if json_schema else None,
            response_json_schema=json_schema,
        )

        def call() -> LlmResponse:
            try:
                response = self._client.models.generate_content(
                    model=self.model, contents=prompt, config=config
                )
            except genai_errors.APIError as exc:
                raise _classify(exc) from exc
            usage = response.usage_metadata
            tokens_in = (usage.prompt_token_count or 0) if usage else 0
            tokens_out = (
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
                if usage
                else 0
            )
            return LlmResponse(
                text=response.text or "",
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                cost_usd=tokens_in / 1e6 * ESTIMATED_USD_PER_M_INPUT_TOKENS
                + tokens_out / 1e6 * ESTIMATED_USD_PER_M_OUTPUT_TOKENS,
            )

        return retry(call, step=f"llm/{self.name}")


@register("tts", "gemini")
class GeminiSynthesizer:
    """English speech for one sentence; the response is a WAV (or raw PCM with its rate)."""

    name = "gemini"

    def __init__(self, settings: Settings, secrets: Secrets, client: Any | None = None) -> None:
        self.model = settings.gemini.tts_model
        self.voice = settings.gemini.tts_voice or DEFAULT_TTS_VOICE
        self._client: Any = client or make_client(secrets)

    def synthesize(self, text: str, out: Path) -> Synthesis:
        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice)
                ),
                language_code="en-US",
            ),
        )

        def call() -> tuple[bytes, str, int]:
            try:
                response = self._client.models.generate_content(
                    model=self.model, contents=text, config=config
                )
            except genai_errors.APIError as exc:
                raise _classify(exc) from exc
            parts = response.candidates[0].content.parts if response.candidates else []
            blob = next((p.inline_data for p in parts or [] if p.inline_data), None)
            if blob is None or not blob.data:
                raise TransientError("gemini tts: risposta senza audio")
            usage = response.usage_metadata
            tokens = (usage.candidates_token_count or 0) if usage else 0
            return blob.data, blob.mime_type or "", tokens

        data, mime, tokens = retry(call, step="dub")
        write_wav(data, mime, out)
        return Synthesis(
            path=out, duration=wav_duration(out),
            cost_usd=tokens / 1e6 * ESTIMATED_USD_PER_M_AUDIO_OUTPUT_TOKENS,
        )  # fmt: skip


def write_wav(data: bytes, mime: str, out: Path) -> None:
    """Save TTS audio: a complete WAV as is, raw 16-bit PCM wrapped with its sample rate."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if data[:4] == b"RIFF":
        out.write_bytes(data)
        return
    match = re.search(r"rate=(\d+)", mime)
    rate = int(match.group(1)) if match else 24_000
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(data)


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


@dataclass(frozen=True)
class Chunk:
    start: float
    length: float
    words: list[Word]


@register("stt", "gemini")
class GeminiTranscriber:
    name = "gemini"

    def __init__(self, settings: Settings, secrets: Secrets, client: Any | None = None) -> None:
        self._model = settings.gemini.stt_model
        self._client: Any = client or make_client(secrets)

    def transcribe(self, audio: Path, language: str) -> Transcription:
        duration = audio_duration(audio)
        chunks: list[Chunk] = []
        with tempfile.TemporaryDirectory(dir=audio.parent) as tmp:
            for i, (start, length) in enumerate(plan_chunks(duration)):
                part = slice_audio(audio, start, length, Path(tmp) / f"chunk{i:03d}.flac")
                words = retry(partial(self._chunk, part, language), step="transcribe")
                _warn_if_truncated(i, words, length)
                shifted = [
                    Word(text=w.text, start=w.start + start, end=w.end + start) for w in words
                ]
                chunks.append(Chunk(start, length, shifted))
        return Transcription(
            provider=self.name,
            language=language,
            duration=duration,
            words=merge_chunks(chunks),
            cost_usd=duration / 3600 * ESTIMATED_USD_PER_AUDIO_HOUR,
        )

    def _chunk(self, path: Path, language: str) -> list[Word]:
        try:
            uploaded = self._client.files.upload(file=path, config={"mime_type": "audio/flac"})
            try:
                response = self._client.models.generate_content(
                    model=self._model,
                    contents=[uploaded],
                    config=types.GenerateContentConfig(
                        audio_transcription_config=types.AudioTranscriptionConfig(
                            language_codes=[language],
                            word_timestamp=True,
                            mode=types.AudioTranscriptionConfigMode.VERBATIM,
                        )
                    ),
                )
            finally:
                self._client.files.delete(name=uploaded.name)
        except genai_errors.APIError as exc:
            raise _classify(exc) from exc
        return words_from_response(response)


def _classify(exc: genai_errors.APIError) -> Exception:
    code = exc.code or 0
    if code == 429 or code >= 500:
        return TransientError(f"gemini: HTTP {code}")
    if code in (401, 403):
        return ProviderError(f"gemini: chiave API non valida o senza permessi (HTTP {code}).")
    return ProviderError(f"gemini: richiesta rifiutata (HTTP {code}): {exc.message or ''}")


def parse_offset(value: str | float | None) -> float:
    """Parse a protobuf Duration string such as `"12.340s"` (or a bare number) into seconds."""
    if value is None:
        raise ValueError("missing offset")
    if isinstance(value, int | float):
        return float(value)
    match = _OFFSET.match(value)
    if not match:
        raise ValueError(f"unparseable offset {value!r}")
    return float(match.group(1))


def words_from_response(response: types.GenerateContentResponse) -> list[Word]:
    words: list[Word] = []
    for candidate in response.candidates or []:
        for part in (candidate.content.parts if candidate.content else None) or []:
            transcription = part.audio_transcription
            for info in (transcription.words if transcription else None) or []:
                if not info.word or not info.word.strip():
                    continue
                start, end = parse_offset(info.start_offset), parse_offset(info.end_offset)
                words.append(Word(text=info.word.strip(), start=start, end=max(start, end)))
        break  # first candidate only
    return words


def plan_chunks(
    duration: float, chunk: float | None = None, overlap: float | None = None
) -> list[tuple[float, float]]:
    """(start, length) pairs: chunks start every `chunk` seconds and run `overlap` seconds over."""
    chunk = CHUNK_SECONDS if chunk is None else chunk
    overlap = OVERLAP_SECONDS if overlap is None else overlap
    if duration <= chunk + overlap:
        return [(0.0, duration)]
    plan = []
    start = 0.0
    while start < duration:
        length = min(chunk + overlap, duration - start)
        plan.append((start, length))
        if start + length >= duration:
            break
        start += chunk
    return plan


def _norm(text: str) -> str:
    return re.sub(r"[^\w]", "", text.lower())


def _boundary(words: list[Word], lo: float, hi: float) -> float:
    """Midpoint of the widest silence between consecutive words inside [lo, hi]."""
    best, boundary = -1.0, (lo + hi) / 2
    inside = [w for w in words if w.end > lo and w.start < hi]
    for a, b in zip(inside, inside[1:], strict=False):
        gap = b.start - a.end
        mid = (a.end + b.start) / 2
        if gap > best and lo <= mid <= hi:
            best, boundary = gap, mid
    return boundary


def merge_chunks(chunks: list[Chunk]) -> list[Word]:
    """Stitch overlapping chunks without duplicating or losing words at the seams."""
    if not chunks:
        return []
    merged = list(chunks[0].words)
    for prev, cur in zip(chunks, chunks[1:], strict=False):
        seam = _boundary(merged, cur.start, prev.start + prev.length)
        merged = [w for w in merged if w.start < seam]
        incoming = [w for w in cur.words if w.start >= seam - SEAM_TOLERANCE]
        merged.extend(_drop_seam_duplicates(merged[-5:], incoming))
    return merged


def _drop_seam_duplicates(tail: list[Word], incoming: list[Word]) -> list[Word]:
    """Drop leading incoming words already in `tail`, matching in order and nearest in time.

    Matching in order keeps genuinely repeated words ("quindi quindi") that sit close together.
    """
    pos, skip = 0, 0
    for head in incoming:
        candidates = [
            j
            for j in range(pos, len(tail))
            if _norm(tail[j].text) == _norm(head.text)
            and abs(tail[j].start - head.start) < DUPLICATE_WINDOW
        ]
        if not candidates:
            break
        pos = min(candidates, key=lambda j: abs(tail[j].start - head.start)) + 1
        skip += 1
    return incoming[skip:]


def _warn_if_truncated(index: int, words: list[Word], length: float) -> None:
    last = words[-1].end if words else 0.0
    if length > 120 and last < length - 60:
        log.warning(
            "gemini: il blocco %d termina a %.0f s su %.0f s: possibile trascrizione troncata",
            index, last, length,
        )  # fmt: skip
