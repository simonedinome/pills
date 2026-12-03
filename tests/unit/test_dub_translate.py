import json
from typing import Any

import pytest

from pillole.core.protocols import LlmResponse
from pillole.core.steps import StepFailed
from pillole.dub.translate import (
    SCHEMA,
    Translated,
    screen_labels,
    system_prompt,
    translate,
    violations,
)
from pillole.transcribe.model import Sentence

SENTENCES = [
    Sentence(id=4, text="Apriamo il menu Prenotazioni.", start=0, end=2, word_ids=[0]),
    Sentence(id=5, text="Poi clicchiamo su Reports.", start=2, end=4, word_ids=[1]),
]
GOOD = [{"id": 4, "text_en": 'Let\'s open the "Prenotazioni" (Bookings) menu.'},
        {"id": 5, "text_en": 'Then we click "Reports".'}]  # fmt: skip


class Scripted:
    name, model = "scripted", "m"

    def __init__(self, *answers: Any) -> None:
        self.answers, self.prompts, self.systems = list(answers), [], []  # type: ignore[var-annotated]

    def complete(self, prompt: str, *, system: str | None = None,
                 json_schema: dict[str, Any] | None = None) -> LlmResponse:  # fmt: skip
        assert json_schema is SCHEMA
        self.prompts.append(prompt)
        self.systems.append(system)
        a = self.answers.pop(0)
        return LlmResponse(text=a if isinstance(a, str) else json.dumps({"sentences": a}),
                           cost_usd=0.01)  # fmt: skip


def _v(answer: list[dict[str, Any]], glossary: list[str], keep: bool = True) -> list[str]:
    return violations(SENTENCES, [Translated.model_validate(a) for a in answer], glossary, keep)


def test_valid_answer() -> None:
    assert _v(GOOD, ["Prenotazioni", "Reports"]) == []


@pytest.mark.parametrize(
    ("answer", "fragment"),
    [
        (GOOD[:1], "mancano"),
        ([*GOOD, {"id": 9, "text_en": "x"}], "non richiesti"),
        (list(reversed(GOOD)), "ordine"),
        ([GOOD[0], {"id": 5, "text_en": " "}], "vuota"),
        ([{"id": 4, "text_en": "Let's open the Bookings menu."}, GOOD[1]], '"Prenotazioni"'),
    ],
)
def test_violations(answer: list[dict[str, Any]], fragment: str) -> None:
    assert any(fragment in p for p in _v(answer, ["Prenotazioni"]))


def test_labels_are_not_checked_when_translating_them() -> None:
    translated = [{"id": 4, "text_en": "Open the Bookings menu."}, GOOD[1]]
    assert _v(translated, ["Prenotazioni"], keep=False) == []
    assert "traducile" in system_prompt(["Prenotazioni"], keep_labels=False)


def test_repair_then_success() -> None:
    llm = Scripted([{"id": 4, "text_en": "Open the Bookings menu."}, GOOD[1]], GOOD)
    texts, cost = translate(SENTENCES, llm, glossary=["Prenotazioni"], screen_labels=["Reports"],
                            keep_labels=True)  # fmt: skip
    assert texts[4].startswith("Let's open") and cost == pytest.approx(0.02)
    assert '"Prenotazioni"' in llm.prompts[1] and "La tua risposta precedente" in llm.prompts[1]
    assert '"Reports"' in llm.systems[0] and "[4] Apriamo il menu Prenotazioni." in llm.prompts[0]


def test_fails_after_three_bad_answers() -> None:
    with pytest.raises(StepFailed, match="dopo 3 tentativi"):
        translate(SENTENCES, Scripted("x", "y", "z"), glossary=[], screen_labels=[],
                  keep_labels=True)  # fmt: skip


def test_screen_labels_keep_short_ui_texts_in_range() -> None:
    frames = [(1.0, ["Reports", "Perf Stats-Daily", "mario.rossi@example.com", "EUR 120,00",
                     "Ciao Valeria Come stai? Ho richiesto una"]),
              (2.0, ["Reports"]), (9.0, ["Corp Accounts"])]  # fmt: skip
    assert screen_labels(frames, 0, 5) == ["Reports", "Perf Stats-Daily"]
