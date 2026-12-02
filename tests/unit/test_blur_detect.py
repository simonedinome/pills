import json
import logging
from pathlib import Path

import pytest

from pillole.blur.classify import FakePiiClassifier, LlmPiiClassifier
from pillole.blur.detect import (
    ClassifyCache,
    Span,
    detect,
    luhn,
    regex_spans,
    sub_box,
)
from pillole.blur.ocr import OcrFrame, OcrLine
from pillole.core import registry
from pillole.core.config import Secrets, Settings
from pillole.core.protocols import LlmResponse
from pillole.core.steps import StepFailed

ALL = ["person_name", "email", "booking_number", "rewards_number", "address", "phone",
       "card_number"]  # fmt: skip


def _cats(text: str) -> list[tuple[str, str]]:
    return [(s.category, text[s.start : s.end]) for s in regex_spans(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mario.rossi@example.com", [("email", "mario.rossi@example.com")]),
        ("Prenotazione 1-2026-88363335801", [("booking_number", "1-2026-88363335801")]),
        ("88363335801", [("booking_number", "88363335801")]),
        ("n. 883633358 confermata", [("booking_number", "883633358")]),
        ("Member ID 6006637805278959", [("rewards_number", "6006637805278959")]),
        ("6006 6378 0527 8959", [("rewards_number", "6006 6378 0527 8959")]),
        ("Carta 4111 1111 1111 1111", [("card_number", "4111 1111 1111 1111")]),
        ("Card: 4111-1111-1111-1111", [("card_number", "4111-1111-1111-1111")]),
        ("Tel. +39 347 123 4567", [("phone", "+39 347 123 4567")]),
        ("chiamare 02 1234 5678", [("phone", "02 1234 5678")]),
    ],
)
def test_regex_positives(text: str, expected: list[tuple[str, str]]) -> None:
    assert _cats(text) == expected


@pytest.mark.parametrize(
    "text",
    ["EUR 189,00", "€ 1.234,56", "02/12/2026", "Hotel Duomo", "Revenue per camera", "ore 10.30",
     "12345678", "Anno 2026", "BK-2026-123", "+39"],
)  # fmt: skip
def test_regex_negatives(text: str) -> None:
    assert regex_spans(text) == []


def test_luhn() -> None:
    assert luhn("4111111111111111") and luhn("79927398713")
    assert not luhn("4111111111111112")


def test_sub_box() -> None:
    line = "Ospite: Mario Rossi"
    box = (100, 10, 290, 30)  # 10 px per char
    assert sub_box(box, line, Span("person_name", 8, 19)) == (170, 10, 290, 30)
    assert sub_box(box, "Mario Rossi", Span("person_name", 0, 11)) == box  # > 70%: whole line


class _ScriptedLlm:
    name = "scripted"
    model = "m"

    def __init__(self, answer: object) -> None:
        self.answer, self.prompts = answer, []  # type: ignore[var-annotated]

    def complete(self, prompt: str, **kw: object) -> LlmResponse:
        self.prompts.append(prompt)
        return LlmResponse(text=json.dumps(self.answer), cost_usd=0.01)


def _llm_classifier(answer: object, monkeypatch: pytest.MonkeyPatch) -> LlmPiiClassifier:
    llm = _ScriptedLlm(answer)
    monkeypatch.setattr(registry, "llm", lambda *a, **k: llm)
    return LlmPiiClassifier(Settings.load(), Secrets(_env_file=None))


def test_llm_classifier_prompt_and_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    clf = _llm_classifier({"hits": [{"line": 1, "category": "person_name", "text": "Mario Rossi"}]},
                          monkeypatch)  # fmt: skip
    hits = clf.classify(["Hotel Duomo", "Ospite: Mario Rossi"], ["Anna Bianchi"])
    assert hits[0].line == 1 and hits[0].text == "Mario Rossi"
    prompt = clf._llm.prompts[0]  # type: ignore[attr-defined]
    assert "Anna Bianchi" in prompt and "[1] Ospite: Mario Rossi" in prompt
    assert clf.cost_usd == pytest.approx(0.01)


def test_llm_classifier_bad_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(StepFailed, match="classificatore"):
        _llm_classifier({"nope": 1}, monkeypatch).classify(["x"], [])


FRAMES = [
    OcrFrame(t=0.0, lines=[
        OcrLine(text="Relatore: Anna Bianchi", box=(800, 10, 1020, 30)),
        OcrLine(text="Ospite: Mario Rossi", box=(100, 100, 290, 120)),
        OcrLine(text="mario.rossi@example.com", box=(300, 100, 530, 120)),
        OcrLine(text="Grand Hotel Lago", box=(600, 100, 760, 120)),
        OcrLine(text="EUR 189,00", box=(800, 100, 900, 120)),
    ]),
    OcrFrame(t=0.5, lines=[OcrLine(text="Ospite: Mario Rossi", box=(100, 80, 290, 100))]),
]  # fmt: skip


def _fake(terms: dict[str, list[str]]) -> FakePiiClassifier:
    settings = Settings.load(overrides={"providers": {"pii": "fake"}, "fake": {"pii_terms": terms}})
    clf = registry.pii_classifier(settings)
    assert isinstance(clf, FakePiiClassifier)
    return clf


def test_detect_maps_hits_to_every_frame_and_respects_keep(tmp_path: Path) -> None:
    clf = _fake({"person_name": ["Mario Rossi", "Anna Bianchi"]})
    cache = ClassifyCache(tmp_path / "c.json", "ctx")
    found = detect(FRAMES, clf, ["Anna Bianchi"], ALL, cache)
    got = sorted((d.t, d.category, d.text) for d in found)
    assert got == [(0.0, "email", "mario.rossi@example.com"), (0.0, "person_name", "Mario Rossi"),
                   (0.5, "person_name", "Mario Rossi")]  # fmt: skip
    assert clf.calls == 1  # every distinct line classified once, in one batch


def test_disabled_categories_are_dropped(tmp_path: Path) -> None:
    found = detect(FRAMES, _fake({}), [], ["person_name"], ClassifyCache(None, "x"))
    assert found == []


def test_cache_avoids_reclassifying(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    clf = _fake({"person_name": ["Mario Rossi"]})
    detect(FRAMES, clf, [], ALL, ClassifyCache(path, "ctx"))
    detect(FRAMES, clf, [], ALL, ClassifyCache(path, "ctx"))
    assert clf.calls == 1
    detect(FRAMES, clf, [], ALL, ClassifyCache(path, "other-keep-list"))
    assert clf.calls == 2


def test_logs_never_contain_detected_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    detect(FRAMES, _fake({"person_name": ["Mario Rossi"]}), [], ALL, ClassifyCache(None, "x"))
    assert caplog.records
    for secret in ("Mario", "Rossi", "mario.rossi", "example.com"):
        assert secret not in caplog.text


def test_sixteen_digits_are_a_card_only_in_card_context() -> None:
    assert luhn("6006637805278959")  # the real member-id example passes Luhn
    assert _cats("6006637805278959") == [("rewards_number", "6006637805278959")]
    assert _cats("VISA 6006637805278959") == [("card_number", "6006637805278959")]
    assert _cats("378282246310005") == [("card_number", "378282246310005")]  # 15-digit Amex
