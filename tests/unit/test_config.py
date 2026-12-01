import os
from pathlib import Path

import pytest

from pillole.core.config import ConfigError, Secrets, Settings


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for key in [k for k in os.environ if k.startswith("PILLOLE_")]:
        monkeypatch.delenv(key)


def _yaml(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cfg.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_without_yaml() -> None:
    s = Settings.load()
    assert s.blur.enabled is True
    assert s.segment.hard_max_seconds == 900
    assert s.languages == ["it", "en"]


def test_precedence_flag_over_env_over_yaml_over_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _yaml(tmp_path, "render: {crf: 30, preset: slow}\nblur: {sample_fps: 3}\n")

    s = Settings.load(cfg)
    assert (s.render.crf, s.render.preset, s.blur.sample_fps) == (30, "slow", 3)
    assert s.render.audio_bitrate == "128k"  # default survives a partial YAML section

    monkeypatch.setenv("PILLOLE_RENDER__CRF", "28")
    s = Settings.load(cfg)
    assert (s.render.crf, s.render.preset) == (28, "slow")

    s = Settings.load(cfg, overrides={"render": {"crf": 18}})
    assert (s.render.crf, s.render.preset, s.blur.sample_fps) == (18, "slow", 3)


def test_nested_override_merges_instead_of_replacing(tmp_path: Path) -> None:
    cfg = _yaml(tmp_path, "blur: {pad_pixels: 9}\n")
    s = Settings.load(cfg, overrides={"blur": {"enabled": False}})
    assert s.blur.enabled is False
    assert s.blur.pad_pixels == 9


def test_default_config_yaml_is_picked_up(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("providers: {stt: elevenlabs}\n", encoding="utf-8")
    assert Settings.load().providers.stt == "elevenlabs"


def test_explicit_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="non trovato"):
        Settings.load(tmp_path / "missing.yaml")


@pytest.mark.parametrize(
    "text",
    ["gemini: {api_key: abc}\n", "azure: {speech_key: abc}\n", "token: abc\n"],
)
def test_secret_in_yaml_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match="segrete"):
        Settings.load(_yaml(tmp_path, text))


def test_keep_visible_is_not_mistaken_for_a_secret(tmp_path: Path) -> None:
    s = Settings.load(_yaml(tmp_path, "blur: {keep_visible: {names: [Anna Bianchi]}}\n"))
    assert s.blur.keep_visible.names == ["Anna Bianchi"]


@pytest.mark.parametrize(
    "text",
    [
        "blur: {unknown_key: 1}\n",
        "segment: {min_seconds: 500, target_max_seconds: 360}\n",
        "blur: {sample_fps: 20, motion_fps: 10}\n",
        "render: {crf: 99}\n",
        "- not a mapping\n",
        "blur: [unclosed\n",
    ],
)
def test_invalid_config_raises_config_error(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        Settings.load(_yaml(tmp_path, text))


def test_section_hash_changes_only_with_its_section() -> None:
    a = Settings.load()
    b = Settings.load(overrides={"blur": {"pad_pixels": 10}})
    assert a.section_hash("blur") != b.section_hash("blur")
    assert a.section_hash("dub") == b.section_hash("dub")
    assert a.section_hash("languages") == b.section_hash("languages")


def test_secrets_from_env_and_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("PILLOLE_GEMINI_API_KEY=from-dotenv\n", encoding="utf-8")
    monkeypatch.setenv("PILLOLE_AZURE_SPEECH_KEY", "from-env")
    secrets = Secrets()
    assert secrets.require("gemini_api_key") == "from-dotenv"
    assert secrets.require("azure_speech_key") == "from-env"
    assert "from-env" not in repr(secrets)
    with pytest.raises(ConfigError, match="PILLOLE_ELEVENLABS_API_KEY"):
        secrets.require("elevenlabs_api_key")


def test_section_hash_accepts_dotted_keys() -> None:
    a = Settings.load()
    b = Settings.load(overrides={"providers": {"tts": "fake"}})
    assert a.section_hash("providers.stt") == b.section_hash("providers.stt")
    assert a.section_hash("providers.tts") != b.section_hash("providers.tts")
