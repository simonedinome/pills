import io
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from google.genai import errors as genai_errors
from google.genai import types

from pillole.core.config import Secrets, Settings
from pillole.core.protocols import Synthesis
from pillole.core.retry import ProviderError
from pillole.dub.synth import synthesize_all, wav_seconds
from pillole.providers.gemini import GeminiSynthesizer, write_wav


def _wav_bytes(seconds: float, rate: int = 24_000, lead: float = 0.0) -> bytes:
    n, pad = round(seconds * rate), round(lead * rate)
    tone = (np.sin(2 * np.pi * 300 * np.arange(n) / rate) * 8000).astype("<i2")
    pcm = np.concatenate([np.zeros(pad, "<i2"), tone, np.zeros(pad, "<i2")])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_write_wav_handles_wav_and_raw_pcm(tmp_path: Path) -> None:
    write_wav(_wav_bytes(1.0), "audio/wav", tmp_path / "a.wav")
    assert wav_seconds(tmp_path / "a.wav") == pytest.approx(1.0)
    raw = np.zeros(16_000, "<i2").tobytes()
    write_wav(raw, "audio/L16;codec=pcm;rate=16000", tmp_path / "b.wav")
    assert wav_seconds(tmp_path / "b.wav") == pytest.approx(1.0)


@dataclass
class FakeModels:
    answers: list[Any]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate_content(self, **kw: Any) -> Any:
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


@dataclass
class FakeClient:
    models: FakeModels


def _audio_response(data: bytes) -> types.GenerateContentResponse:
    part = types.Part(inline_data=types.Blob(data=data, mime_type="audio/wav"))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(candidates_token_count=100),
    )


def test_gemini_tts_request_and_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pillole.core.retry.time.sleep", lambda _: None)
    err = genai_errors.APIError(503, {"error": {"message": "busy", "status": "S"}})
    models = FakeModels([err, _audio_response(_wav_bytes(2.0))])
    tts = GeminiSynthesizer(Settings.load(), Secrets(_env_file=None), client=FakeClient(models))
    result = tts.synthesize("Open the menu.", tmp_path / "x.wav")
    assert result.duration == pytest.approx(2.0) and result.cost_usd > 0
    cfg = models.calls[-1]["config"]
    assert cfg.response_modalities == ["AUDIO"]
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Aoede"
    assert cfg.speech_config.language_code == "en-US"
    assert models.calls[-1]["model"] == "gemini-3.8-flash-tts"
    bad = genai_errors.APIError(400, {"error": {"message": "no", "status": "S"}})
    tts2 = GeminiSynthesizer(Settings.load(), Secrets(_env_file=None),
                             client=FakeClient(FakeModels([bad])))  # fmt: skip
    with pytest.raises(ProviderError):
        tts2.synthesize("x", tmp_path / "y.wav")


class CountingTts:
    name, model, voice = "counting", "m1", "v1"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def synthesize(self, text: str, out: Path) -> Synthesis:
        self.calls.append(text)
        out.write_bytes(_wav_bytes(1.0, lead=0.5))  # 0.5 s of silence on each side
        return Synthesis(path=out, duration=2.0, cost_usd=0.001)


def test_clips_are_trimmed_cached_and_resumed(tmp_path: Path) -> None:
    tts = CountingTts()
    texts = {1: "Hello.", 2: "Open the menu.", 3: "Hello."}
    clips, cost = synthesize_all(texts, tts, tmp_path / "clips")
    assert sorted(tts.calls) == ["Hello.", "Open the menu."]  # identical text synthesised once
    assert clips[1].path == clips[3].path and cost == pytest.approx(0.002)
    assert clips[2].duration == pytest.approx(1.0, abs=0.12)  # silence trimmed
    info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate",
                           "-of", "csv=p=0", str(clips[2].path)], capture_output=True,
                          text=True).stdout.strip()  # fmt: skip
    assert info == "48000"
    tts.calls.clear()
    synthesize_all({**texts, 4: "New sentence."}, tts, tmp_path / "clips")
    assert tts.calls == ["New sentence."]  # only what is missing


def test_silent_clip_is_kept_untrimmed(tmp_path: Path) -> None:
    class Silent(CountingTts):
        def synthesize(self, text: str, out: Path) -> Synthesis:
            with wave.open(str(out), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(24_000)
                w.writeframes(b"\0\0" * 24_000)
            return Synthesis(path=out, duration=1.0)

    clips, _ = synthesize_all({1: "..."}, Silent(), tmp_path)
    assert clips[1].duration == pytest.approx(1.0, abs=0.01)
