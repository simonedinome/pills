import json
import wave
from pathlib import Path

import pytest

from pillole.core import registry
from pillole.core.config import ConfigError, Secrets, Settings
from pillole.core.protocols import Llm, Synthesizer, Transcriber
from pillole.core.retry import TransientError, retry
from pillole.core.steps import StepFailed


def _settings(tmp_path: Path, **fake: object) -> Settings:
    return Settings.load(
        None,
        overrides={"providers": {"stt": "fake", "tts": "fake", "llm": "fake"}, "fake": fake},
    )


def test_unknown_provider_lists_available() -> None:
    settings = Settings.load(overrides={"providers": {"stt": "whisperx"}})
    with pytest.raises(ConfigError, match=r"STT sconosciuto: 'whisperx'.*fake"):
        registry.transcriber(settings)


def test_duplicate_registration_rejected() -> None:
    @registry.register("llm", "dup-test")
    class A:
        name = "dup-test"

    with pytest.raises(ValueError, match="already registered"):

        @registry.register("llm", "dup-test")
        class B:
            name = "dup-test"


def test_provider_must_match_protocol() -> None:
    @registry.register("tts", "broken-test")
    class Broken:
        def __init__(self, settings: Settings, secrets: Secrets) -> None:
            pass

    with pytest.raises(TypeError, match="Synthesizer"):
        registry.create("tts", "broken-test", Settings.load())


def test_fake_transcriber_replays_fixture(tmp_path: Path) -> None:
    fixture = tmp_path / "t.json"
    fixture.write_text(json.dumps({"words": [{"text": "Ciao", "start": 0.1, "end": 0.4}]}))
    stt = registry.transcriber(_settings(tmp_path, transcript=str(fixture)))
    assert isinstance(stt, Transcriber)
    result = stt.transcribe(tmp_path / "audio.flac", "it")
    assert [w.text for w in result.words] == ["Ciao"]
    assert result.duration == pytest.approx(0.4)


def test_fake_transcriber_without_fixture_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="fake.transcript"):
        registry.transcriber(_settings(tmp_path)).transcribe(tmp_path / "a.flac", "it")


def test_fake_llm_replays_in_order_and_records_prompts(tmp_path: Path) -> None:
    fixture = tmp_path / "llm.json"
    fixture.write_text(json.dumps(["primo", {"segments": []}]))
    llm = registry.llm(_settings(tmp_path, llm_responses=str(fixture)))
    assert isinstance(llm, Llm)
    assert llm.complete("p1").text == "primo"
    assert json.loads(llm.complete("p2").text) == {"segments": []}
    assert llm.prompts == ["p1", "p2"]  # type: ignore[attr-defined]
    with pytest.raises(ConfigError, match="esaurite"):
        llm.complete("p3")


def test_fake_synthesizer_writes_wav_of_expected_length(tmp_path: Path) -> None:
    tts = registry.synthesizer(_settings(tmp_path, tts_seconds_per_word=0.5))
    assert isinstance(tts, Synthesizer)
    out = tmp_path / "clips" / "s1.wav"
    result = tts.synthesize("Now open the menu", out)
    assert result.duration == pytest.approx(2.0)
    with wave.open(str(out)) as wav:
        assert wav.getnframes() / wav.getframerate() == pytest.approx(2.0)


def test_retry_succeeds_after_transient_errors() -> None:
    calls: list[int] = []
    delays: list[float] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise TransientError("503")
        return "ok"

    assert retry(flaky, step="transcribe", sleep=delays.append) == "ok"
    assert delays == [1.0, 2.0]


def test_retry_gives_up_after_three_retries() -> None:
    calls: list[int] = []
    delays: list[float] = []

    def down() -> None:
        calls.append(1)
        raise TransientError("timeout")

    with pytest.raises(StepFailed, match="dopo 4 tentativi: timeout") as info:
        retry(down, step="transcribe", sleep=delays.append)
    assert info.value.step == "transcribe"
    assert len(calls) == 4
    assert delays == [1.0, 2.0, 4.0]


def test_retry_does_not_retry_permanent_errors() -> None:
    calls: list[int] = []

    def unauthorized() -> None:
        calls.append(1)
        raise PermissionError("401")

    with pytest.raises(PermissionError):
        retry(unauthorized, step="transcribe", sleep=lambda _: None)
    assert len(calls) == 1
