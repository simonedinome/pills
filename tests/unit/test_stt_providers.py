"""Contract tests: recorded provider responses → valid transcript.json (SPEC-transcribe crit. 1)."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from pillole.core import registry
from pillole.core.config import ConfigError, Secrets, Settings
from pillole.core.retry import ProviderError
from pillole.core.steps import StepFailed
from pillole.providers.azure import normalize_azure
from pillole.transcribe.model import invariant_violations
from pillole.transcribe.normalize import build_transcript

FIXTURES = Path(__file__).parent.parent / "fixtures" / "providers"
EXPECTED = ["Buongiorno a tutti.", "Oggi vediamo le tariffe."]


def _fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> Secrets:
    monkeypatch.setenv("PILLOLE_AZURE_SPEECH_KEY", "test-azure")
    monkeypatch.setenv("PILLOLE_ELEVENLABS_API_KEY", "test-11")
    return Secrets(_env_file=None)


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    path = tmp_path / "audio.flac"
    path.write_bytes(b"fLaC fake audio")
    return path


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pillole.core.retry.time.sleep", lambda _: None)


def _stt(name: str, secrets: Secrets) -> Any:
    return registry.transcriber(Settings.load(overrides={"providers": {"stt": name}}), secrets)


@respx.mock
def test_azure_contract(secrets: Secrets, audio: Path) -> None:
    route = respx.post(
        "https://westeurope.api.cognitive.microsoft.com/speechtotext/transcriptions:transcribe",
        params={"api-version": "2025-10-15"},
    ).mock(return_value=httpx.Response(200, json=_fixture("azure_stt_synthetic.json")))
    raw = _stt("azure", secrets).transcribe(audio, "it")
    request = route.calls.last.request
    assert request.headers["Ocp-Apim-Subscription-Key"] == "test-azure"
    body = request.content.decode(errors="replace")
    assert 'name="audio"' in body and '{"locales": ["it-IT"]}' in body
    transcript = build_transcript(raw)
    assert invariant_violations(transcript) == []
    assert [s.text for s in transcript.sentences] == EXPECTED
    assert transcript.words[0].start == pytest.approx(1.2)
    assert transcript.duration == pytest.approx(6.2)
    assert raw.cost_usd > 0


@respx.mock
def test_elevenlabs_contract(secrets: Secrets, audio: Path) -> None:
    route = respx.post("https://api.elevenlabs.io/v1/speech-to-text").mock(
        return_value=httpx.Response(200, json=_fixture("elevenlabs_stt_synthetic.json"))
    )
    raw = _stt("elevenlabs", secrets).transcribe(audio, "it")
    request = route.calls.last.request
    assert request.headers["xi-api-key"] == "test-11"
    body = request.content.decode(errors="replace")
    for field, value in [("model_id", "scribe_v2"), ("timestamps_granularity", "word"),
                         ("language_code", "it")]:  # fmt: skip
        assert f'name="{field}"\r\n\r\n{value}' in body
    transcript = build_transcript(raw)
    assert invariant_violations(transcript) == []
    assert [s.text for s in transcript.sentences] == EXPECTED
    assert "(risate)" not in [w.text for w in transcript.words]


def test_azure_phrase_without_words_is_interpolated() -> None:
    raw = normalize_azure(
        {"durationMilliseconds": 3000,
         "phrases": [{"offsetMilliseconds": 1000, "durationMilliseconds": 1000,
                      "text": "aa bb", "confidence": 0.9}]},
        "it",
    )  # fmt: skip
    assert [(w.text, w.start, w.end) for w in raw.words] == [("aa", 1.0, 1.5), ("bb", 1.5, 2.0)]


@respx.mock
def test_transient_errors_are_retried_then_succeed(secrets: Secrets, audio: Path) -> None:
    route = respx.post("https://api.elevenlabs.io/v1/speech-to-text").mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectTimeout("slow"),
            httpx.Response(200, json=_fixture("elevenlabs_stt_synthetic.json")),
        ]
    )
    raw = _stt("elevenlabs", secrets).transcribe(audio, "it")
    assert route.call_count == 3
    assert raw.words


@respx.mock
def test_retries_exhausted_fail_the_step(secrets: Secrets, audio: Path) -> None:
    route = respx.post("https://api.elevenlabs.io/v1/speech-to-text").mock(
        return_value=httpx.Response(429)
    )
    with pytest.raises(StepFailed, match="dopo 4 tentativi"):
        _stt("elevenlabs", secrets).transcribe(audio, "it")
    assert route.call_count == 4


@respx.mock
@pytest.mark.parametrize(("status", "match"), [(401, "chiave API"), (400, "rifiutata")])
def test_permanent_errors_are_not_retried(
    secrets: Secrets, audio: Path, status: int, match: str
) -> None:
    route = respx.post("https://api.elevenlabs.io/v1/speech-to-text").mock(
        return_value=httpx.Response(status, text="bad")
    )
    with pytest.raises(ProviderError, match=match):
        _stt("elevenlabs", secrets).transcribe(audio, "it")
    assert route.call_count == 1


@respx.mock
def test_non_json_body(secrets: Secrets, audio: Path) -> None:
    respx.post("https://api.elevenlabs.io/v1/speech-to-text").mock(
        return_value=httpx.Response(200, text="<html>")
    )
    with pytest.raises(ProviderError, match="non JSON"):
        _stt("elevenlabs", secrets).transcribe(audio, "it")


def test_missing_key_is_a_clear_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PILLOLE_AZURE_SPEECH_KEY", raising=False)
    with pytest.raises(ConfigError, match="PILLOLE_AZURE_SPEECH_KEY"):
        _stt("azure", Secrets(_env_file=None))


def test_azure_rejects_oversized_audio(
    secrets: Secrets, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = tmp_path / "big.flac"
    big.write_bytes(b"x")
    monkeypatch.setattr("pillole.providers.azure.MAX_AUDIO_BYTES", 1)
    with pytest.raises(ConfigError, match="250 MB"):
        _stt("azure", secrets).transcribe(big, "it")
