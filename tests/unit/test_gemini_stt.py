"""Gemini STT: response parsing, chunk planning and seam merging (SPEC-transcribe criteria 1, 3)."""

import random
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from google.genai import errors as genai_errors
from google.genai import types

from pillole.core.config import Secrets, Settings
from pillole.core.protocols import Word
from pillole.core.retry import ProviderError
from pillole.core.steps import StepFailed
from pillole.providers import gemini
from pillole.providers.gemini import (
    Chunk,
    GeminiTranscriber,
    merge_chunks,
    parse_offset,
    plan_chunks,
    words_from_response,
)
from pillole.transcribe.model import invariant_violations
from pillole.transcribe.normalize import build_transcript


def _response(words: list[tuple[str, float, float]]) -> types.GenerateContentResponse:
    infos = [types.WordInfo(word=t, start_offset=f"{s:.3f}s", end_offset=f"{e:.3f}s")
             for t, s, e in words]  # fmt: skip
    part = types.Part(audio_transcription=types.Transcription(words=infos))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
    )


@pytest.mark.parametrize(("raw", "seconds"), [("12.340s", 12.34), ("3s", 3.0), ("0.5", 0.5),
                                              (1.25, 1.25)])  # fmt: skip
def test_parse_offset(raw: Any, seconds: float) -> None:
    assert parse_offset(raw) == pytest.approx(seconds)


@pytest.mark.parametrize("raw", [None, "abc", "1.2ms"])
def test_parse_offset_rejects(raw: Any) -> None:
    with pytest.raises(ValueError):
        parse_offset(raw)


def test_words_from_sdk_response() -> None:
    response = _response([("Buongiorno", 1.2, 1.74), (" ", 1.74, 1.8), ("tutti.", 1.8, 2.3)])
    words = words_from_response(response)
    assert [(w.text, w.start) for w in words] == [("Buongiorno", 1.2), ("tutti.", 1.8)]
    assert words_from_response(types.GenerateContentResponse(candidates=[])) == []


def test_plan_chunks() -> None:
    assert plan_chunks(300) == [(0.0, 300)]
    assert plan_chunks(605) == [(0.0, 605)]
    assert plan_chunks(1500) == [(0.0, 605.0), (600.0, 605.0), (1200.0, 300.0)]
    plan = plan_chunks(3612.4)
    assert plan[-1][0] + plan[-1][1] == pytest.approx(3612.4)
    assert all(b[0] < a[0] + a[1] for a, b in zip(plan, plan[1:], strict=False))


def _truth(seed: int, duration: float) -> list[Word]:
    rng = random.Random(seed)
    words, t = [], 0.3
    vocab = ["la", "prenotazione", "tariffa", "camera", "ok", "quindi", "Hotel", "Roma"]
    while t < duration - 1:
        length = rng.uniform(0.15, 0.6)
        words.append(Word(text=rng.choice(vocab), start=round(t, 3), end=round(t + length, 3)))
        t += length + rng.choice([0.05, 0.08, 0.12, 0.3, 0.9])
    return words


def _chunks_from_truth(truth: list[Word], duration: float, rng: random.Random,
                       chunk: float, overlap: float) -> list[Chunk]:  # fmt: skip
    """What each chunk request would return: words inside the window, jittered by ±0.08 s."""
    chunks = []
    for start, length in plan_chunks(duration, chunk, overlap):
        seen = []
        for w in truth:
            if w.start >= start and w.end <= start + length:
                j = rng.uniform(-0.08, 0.08)
                s = max(start, w.start + j)
                seen.append(Word(text=w.text, start=s, end=max(s, w.end + j)))
        chunks.append(Chunk(start, length, seen))
    return chunks


@pytest.mark.parametrize("seed", range(200))
def test_merge_neither_duplicates_nor_loses_words(seed: int) -> None:
    duration = 95.0
    truth = _truth(seed, duration)
    chunks = _chunks_from_truth(truth, duration, random.Random(seed + 1000), 20.0, 5.0)
    merged = merge_chunks(chunks)
    assert [w.text for w in merged] == [w.text for w in truth]
    for got, want in zip(merged, truth, strict=True):
        assert abs(got.start - want.start) <= 0.1


def test_merge_single_and_empty() -> None:
    words = [Word(text="a", start=0, end=1)]
    assert merge_chunks([Chunk(0, 10, words)]) == words
    assert merge_chunks([]) == []


@dataclass
class FakeClient:
    """Stands in for genai.Client: answers each chunk from a ground-truth word list."""

    truth: list[Word]
    starts: list[float]
    errors: list[Exception] = field(default_factory=list)
    calls: int = 0
    deleted: list[str] = field(default_factory=list)
    configs: list[Any] = field(default_factory=list)

    @property
    def files(self) -> "FakeClient":
        return self

    @property
    def models(self) -> "FakeClient":
        return self

    def upload(self, file: Path, config: dict[str, str]) -> types.File:
        return types.File(name=f"files/{Path(file).stem}", mime_type=config["mime_type"])

    def delete(self, name: str) -> None:
        self.deleted.append(name)

    def generate_content(self, model: str, contents: list[Any], config: Any) -> Any:
        self.configs.append(config)
        if self.errors:
            raise self.errors.pop(0)
        index = int(contents[0].name.removeprefix("files/chunk"))
        start = self.starts[index]
        end = (
            self.starts[index + 1] + gemini.OVERLAP_SECONDS if index + 1 < len(self.starts) else 1e9
        )
        return _response([(w.text, w.start - start, w.end - start)
                          for w in self.truth if w.start >= start and w.end <= end])  # fmt: skip


def _audio(tmp_path: Path, seconds: float) -> Path:
    path = tmp_path / "audio.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-t", str(seconds), "-c:a", "flac", str(path)], check=True)  # fmt: skip
    return path


def test_transcriber_end_to_end_with_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gemini, "CHUNK_SECONDS", 10.0)
    audio = _audio(tmp_path, 32)
    truth = _truth(7, 32)
    starts = [s for s, _ in plan_chunks(32, 10.0, 5.0)]
    client = FakeClient(truth, starts)
    stt = GeminiTranscriber(Settings.load(), Secrets(_env_file=None), client=client)
    raw = stt.transcribe(audio, "it")
    assert [w.text for w in raw.words] == [w.text for w in truth]
    assert len(client.deleted) == len(starts) == 3
    cfg = client.configs[0].audio_transcription_config
    assert cfg.word_timestamp is True and cfg.language_codes == ["it"]
    assert invariant_violations(build_transcript(raw)) == []


def _api_error(code: int) -> genai_errors.APIError:
    return genai_errors.APIError(code, {"error": {"message": "x", "status": "S"}})


def test_transient_api_errors_are_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pillole.core.retry.time.sleep", lambda _: None)
    client = FakeClient(_truth(1, 5), [0.0], errors=[_api_error(503), _api_error(429)])
    stt = GeminiTranscriber(Settings.load(), Secrets(_env_file=None), client=client)
    assert stt.transcribe(_audio(tmp_path, 5), "it").words
    assert len(client.configs) == 3


def test_permanent_and_exhausted_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pillole.core.retry.time.sleep", lambda _: None)
    audio = _audio(tmp_path, 5)
    client = FakeClient([], [0.0], errors=[_api_error(403)])
    with pytest.raises(ProviderError, match="chiave API"):
        GeminiTranscriber(Settings.load(), Secrets(_env_file=None), client).transcribe(audio, "it")
    client = FakeClient([], [0.0], errors=[_api_error(500)] * 4)
    with pytest.raises(StepFailed, match="4 tentativi"):
        GeminiTranscriber(Settings.load(), Secrets(_env_file=None), client).transcribe(audio, "it")
    assert len(client.deleted) == 4  # every uploaded file is cleaned up, even on failure


def test_real_client_targets_v1beta(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live run (2026-12-02): v1 rejects `audioTranscriptionConfig` with HTTP 400."""
    captured: dict[str, Any] = {}

    def fake_client(**kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(gemini.genai, "Client", fake_client)
    monkeypatch.setenv("PILLOLE_GEMINI_API_KEY", "k")
    GeminiTranscriber(Settings.load(), Secrets(_env_file=None))
    assert captured["http_options"].api_version == "v1beta"
    assert captured["api_key"] == "k"
