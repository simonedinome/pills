"""Layered configuration: CLI flags > PILLOLE_* env > YAML > code defaults.

Secrets never come from YAML: they live in `Secrets`, read from the environment or `.env`.
"""

from __future__ import annotations

import hashlib
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

DEFAULT_CONFIG_PATH = Path("config.yaml")
ENV_PREFIX = "PILLOLE_"

PiiCategory = Literal[
    "person_name", "email", "booking_number", "rewards_number", "address", "phone", "card_number"
]
Language = Literal["it", "en"]
SegmentType = Literal["intro", "qa", "tutorial", "concetti", "altro"]

_SECRET_KEY = re.compile(r"(^|_)(api_?key|key|secret|token|password)($|_)", re.IGNORECASE)
_yaml_data: ContextVar[dict[str, Any]] = ContextVar("_yaml_data", default={})  # noqa: B039


class ConfigError(Exception):
    """Invalid or unsafe configuration. Messages are user-facing (Italian)."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProvidersSettings(_Section):
    stt: str = "azure"
    tts: str = "gemini"  # only gemini is implemented so far
    llm: str = "gemini"
    pii: str = "llm"  # llm | fake: classifies names and addresses in OCR text


class AzureSettings(_Section):
    region: str = "westeurope"
    stt_locale: str = "it-IT"
    tts_voice: str = "en-GB-RyanNeural"


class ElevenLabsSettings(_Section):
    stt_model: str = "scribe_v2"
    tts_model: str = ""
    tts_voice_id: str = ""


class GeminiSettings(_Section):
    stt_model: str = "gemini-3.5-transcribe"
    tts_model: str = "gemini-3.8-flash-tts"
    tts_voice: str = "Aoede"
    llm_model: str = "gemini-3.8-flash"


def _default_include_types() -> list[SegmentType]:
    return ["tutorial", "concetti"]


class SegmentSettings(_Section):
    min_seconds: float = Field(60, gt=0)
    target_max_seconds: float = Field(360, gt=0)
    hard_max_seconds: float = Field(900, gt=0)
    include_types: list[SegmentType] = Field(default_factory=_default_include_types, min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> SegmentSettings:
        if not self.min_seconds <= self.target_max_seconds <= self.hard_max_seconds:
            raise ValueError("serve min_seconds <= target_max_seconds <= hard_max_seconds")
        return self


class KeepVisibleSettings(_Section):
    names: list[str] = Field(default_factory=list)
    hotel_names: bool = True
    prices: bool = True


def _all_categories() -> list[PiiCategory]:
    return [
        "person_name",
        "email",
        "booking_number",
        "rewards_number",
        "address",
        "phone",
        "card_number",
    ]


class BlurSettings(_Section):
    enabled: bool = True
    categories: list[PiiCategory] = Field(default_factory=_all_categories)
    keep_visible: KeepVisibleSettings = Field(default_factory=KeepVisibleSettings)
    style: Literal["solid", "gaussian", "pixelate"] = "solid"
    ocr_engine: Literal["rapidocr"] = "rapidocr"
    sample_fps: float = Field(2, gt=0)
    motion_fps: float = Field(10, gt=0)
    pad_seconds: float = Field(0.5, ge=0)
    pad_pixels: int = Field(6, ge=0)

    @model_validator(mode="after")
    def _fps(self) -> BlurSettings:
        if self.motion_fps < self.sample_fps:
            raise ValueError("motion_fps deve essere >= sample_fps")
        return self


class DubSettings(_Section):
    max_stretch: float = Field(0.15, ge=0, le=1)
    keep_ui_labels_original: bool = True
    glossary: list[str] = Field(default_factory=list)


class RenderSettings(_Section):
    pad_before: float = Field(0.2, ge=0)
    pad_after: float = Field(0.4, ge=0)
    crf: int = Field(23, ge=0, le=51)
    preset: str = "veryfast"
    audio_bitrate: str = "128k"


def _default_languages() -> list[Language]:
    return ["it", "en"]


class GeminiPrices(_Section):
    stt_per_ora_audio: float = Field(0.50, ge=0)
    llm_input_per_mtoken: float = Field(0.30, ge=0)
    llm_output_per_mtoken: float = Field(2.50, ge=0)
    tts_output_per_mtoken: float = Field(10.0, ge=0)


class AudioPrices(_Section):
    stt_per_ora_audio: float = Field(1.0, ge=0)


def _elevenlabs_prices() -> AudioPrices:
    return AudioPrices(stt_per_ora_audio=0.40)


class PricesSettings(_Section):
    """USD list-price estimates used for costs and forecasts: put your contract's prices here."""

    gemini: GeminiPrices = Field(default_factory=GeminiPrices)
    azure: AudioPrices = Field(default_factory=AudioPrices)
    elevenlabs: AudioPrices = Field(default_factory=_elevenlabs_prices)


class FakeSettings(_Section):
    """Fixtures replayed by the `fake` providers (offline tests and demos)."""

    transcript: Path | None = None
    llm_responses: Path | None = None
    tts_seconds_per_word: float = Field(0.4, gt=0)
    pii_terms: dict[str, list[str]] = Field(default_factory=dict)  # category -> exact terms


class _YamlSource(PydanticBaseSettingsSource):
    """Feeds the YAML mapping loaded by `Settings.load` into pydantic-settings."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return _yaml_data.get().get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(_yaml_data.get())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX, env_nested_delimiter="__", extra="forbid"
    )

    languages: list[Language] = Field(default_factory=_default_languages, min_length=1)
    providers: ProvidersSettings = Field(default_factory=ProvidersSettings)
    azure: AzureSettings = Field(default_factory=AzureSettings)
    elevenlabs: ElevenLabsSettings = Field(default_factory=ElevenLabsSettings)
    gemini: GeminiSettings = Field(default_factory=GeminiSettings)
    segment: SegmentSettings = Field(default_factory=SegmentSettings)
    blur: BlurSettings = Field(default_factory=BlurSettings)
    dub: DubSettings = Field(default_factory=DubSettings)
    render: RenderSettings = Field(default_factory=RenderSettings)
    prezzi: PricesSettings = Field(default_factory=PricesSettings)
    fake: FakeSettings = Field(default_factory=FakeSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, env_settings, _YamlSource(settings_cls)

    @classmethod
    def load(cls, path: Path | None = None, overrides: dict[str, Any] | None = None) -> Settings:
        """Build settings from YAML (`path`, default `config.yaml` if present), env and overrides.

        `overrides` carries CLI flags and code-level overrides and wins over everything else.
        """
        data = _read_yaml(path)
        token = _yaml_data.set(data)
        try:
            return cls(**(overrides or {}))
        except ValidationError as exc:
            raise ConfigError(f"Configurazione non valida:\n{exc}") from exc
        finally:
            _yaml_data.reset(token)

    def section_hash(self, section: str) -> str:
        """Stable hash of a config section or dotted key (e.g. `blur`, `providers.stt`)."""
        value: Any = self
        for part in section.split("."):
            value = getattr(value, part)
        payload = value.model_dump_json() if isinstance(value, BaseModel) else repr(value)
        return hashlib.sha256(payload.encode()).hexdigest()


class Secrets(BaseSettings):
    """API keys, read only from the environment or `.env`."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, env_file=".env", extra="ignore")

    azure_speech_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None

    def require(self, name: str) -> str:
        value: SecretStr | None = getattr(self, name)
        if value is None or not value.get_secret_value():
            env_name = f"{ENV_PREFIX}{name.upper()}"
            raise ConfigError(f"Manca la chiave {env_name}: impostala in .env o nell'ambiente.")
        return value.get_secret_value()


def _read_yaml(path: Path | None) -> dict[str, Any]:
    if path is None:
        if not DEFAULT_CONFIG_PATH.exists():
            return {}
        path = DEFAULT_CONFIG_PATH
    if not path.exists():
        raise ConfigError(f"File di configurazione non trovato: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML non valido in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: la radice del YAML deve essere una mappa")
    leaked = list(_secret_keys(data))
    if leaked:
        raise ConfigError(
            f"{path} contiene chiavi segrete ({', '.join(leaked)}): "
            "i segreti vanno solo in .env o nelle variabili d'ambiente."
        )
    return data


def _secret_keys(data: dict[str, Any], prefix: str = "") -> list[str]:
    found: list[str] = []
    for key, value in data.items():
        dotted = f"{prefix}{key}"
        if _SECRET_KEY.search(str(key)):
            found.append(dotted)
        if isinstance(value, dict):
            found.extend(_secret_keys(value, f"{dotted}."))
    return found
