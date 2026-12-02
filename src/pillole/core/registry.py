"""Provider registry: `providers.stt|tts|llm` in config pick the implementation by name."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Literal, TypeVar

from pillole.core.config import ConfigError, Secrets, Settings
from pillole.core.protocols import Llm, PiiClassifier, Synthesizer, Transcriber

Kind = Literal["stt", "tts", "llm", "pii"]
Factory = Callable[[Settings, Secrets], object]
F = TypeVar("F", bound=Factory)

_REGISTRY: dict[Kind, dict[str, Factory]] = {"stt": {}, "tts": {}, "llm": {}, "pii": {}}
_PROTOCOLS: dict[Kind, type] = {
    "stt": Transcriber,
    "tts": Synthesizer,
    "llm": Llm,
    "pii": PiiClassifier,
}
_LABELS: dict[Kind, str] = {"stt": "STT", "tts": "TTS", "llm": "LLM", "pii": "classificatore PII"}


def register(kind: Kind, name: str) -> Callable[[F], F]:
    """Register a provider class (or factory) taking `(settings, secrets)`."""

    def decorator(factory: F) -> F:
        existing = _REGISTRY[kind].get(name)
        if existing is not None and existing is not factory:
            raise ValueError(f"provider {kind}/{name} already registered")
        _REGISTRY[kind][name] = factory
        return factory

    return decorator


def available(kind: Kind) -> list[str]:
    _load_builtin()
    return sorted(_REGISTRY[kind])


def create(kind: Kind, name: str, settings: Settings, secrets: Secrets | None = None) -> object:
    _load_builtin()
    factory = _REGISTRY[kind].get(name)
    if factory is None:
        choices = ", ".join(available(kind)) or "nessuno"
        raise ConfigError(f"Provider {_LABELS[kind]} sconosciuto: '{name}'. Disponibili: {choices}")
    provider = factory(settings, secrets or Secrets())
    if not isinstance(provider, _PROTOCOLS[kind]):
        raise TypeError(f"{name} does not implement {_PROTOCOLS[kind].__name__}")
    return provider


def transcriber(settings: Settings, secrets: Secrets | None = None) -> Transcriber:
    p = create("stt", settings.providers.stt, settings, secrets)
    assert isinstance(p, Transcriber)
    return p


def synthesizer(settings: Settings, secrets: Secrets | None = None) -> Synthesizer:
    p = create("tts", settings.providers.tts, settings, secrets)
    assert isinstance(p, Synthesizer)
    return p


def llm(settings: Settings, secrets: Secrets | None = None) -> Llm:
    p = create("llm", settings.providers.llm, settings, secrets)
    assert isinstance(p, Llm)
    return p


def pii_classifier(settings: Settings, secrets: Secrets | None = None) -> PiiClassifier:
    p = create("pii", settings.providers.pii, settings, secrets)
    assert isinstance(p, PiiClassifier)
    return p


def _load_builtin() -> None:
    importlib.import_module("pillole.providers")
