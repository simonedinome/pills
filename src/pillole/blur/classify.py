"""PII classifiers for OCR lines: `llm` (default) and `fake` (offline tests)."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

from pillole.core import registry
from pillole.core.config import Secrets, Settings
from pillole.core.protocols import PiiHit
from pillole.core.registry import register
from pillole.core.steps import StepFailed

LLM_CATEGORIES = ["person_name", "address", "booking_number", "rewards_number"]

SYSTEM = resources.files("pillole.blur.prompts").joinpath("classify_it.md").read_text("utf-8")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "hits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "line": {"type": "integer"},
                    "category": {"type": "string", "enum": LLM_CATEGORIES},
                    "text": {"type": "string"},
                },
                "required": ["line", "category", "text"],
            },
        }
    },
    "required": ["hits"],
}


@register("pii", "llm")
class LlmPiiClassifier:
    name = "llm"

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._llm = registry.llm(settings, secrets)
        self.model = str(getattr(self._llm, "model", self._llm.name))
        self.cost_usd = 0.0

    def classify(self, lines: list[str], keep_visible: list[str]) -> list[PiiHit]:
        keep = ", ".join(keep_visible) or "(nessuno)"
        numbered = "\n".join(f"[{i}] {t}" for i, t in enumerate(lines))
        prompt = f"Da lasciare visibili: {keep}\n\nRighe:\n{numbered}"
        response = self._llm.complete(prompt, system=SYSTEM, json_schema=SCHEMA)
        self.cost_usd += response.cost_usd
        try:
            data = json.loads(response.text)
            return [PiiHit.model_validate(h) for h in data["hits"]]
        except (ValueError, KeyError, TypeError) as exc:
            raise StepFailed(
                "blur_detect", f"risposta del classificatore non valida: {exc}"
            ) from exc


@register("pii", "fake")
class FakePiiClassifier:
    """Flags configured terms (`fake.pii_terms`: category -> terms) wherever they appear."""

    name = "fake"
    model = "fake"
    cost_usd = 0.0

    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self._terms = settings.fake.pii_terms
        self.calls = 0

    def classify(self, lines: list[str], keep_visible: list[str]) -> list[PiiHit]:
        self.calls += 1
        return [
            PiiHit(line=i, category=category, text=term)
            for i, line in enumerate(lines)
            for category, terms in self._terms.items()
            for term in terms
            if term.lower() in line.lower()
        ]
