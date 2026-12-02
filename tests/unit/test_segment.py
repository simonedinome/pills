"""SPEC-segment criteria 1, 2 and 4: validation rules and the repair loop."""

import json
from typing import Any

import pytest

from pillole.core.config import SegmentSettings
from pillole.core.protocols import LlmResponse
from pillole.core.steps import StepFailed
from pillole.segment.model import SegmentDraft, Segments
from pillole.segment.segmenter import JSON_SCHEMA, build_prompt, parse, segment
from pillole.segment.validate import violations, warnings
from pillole.transcribe.model import Sentence, Transcript, TranscriptWord

SETTINGS = SegmentSettings()  # 60 / 360 / 900 s, exports tutorial + concetti


def _transcript(n: int = 60, seconds: float = 10.0) -> Transcript:
    """n sentences of one word each, `seconds` long, back to back."""
    words = [TranscriptWord(id=i, text=f"parola{i}.", start=i * seconds, end=(i + 1) * seconds)
             for i in range(n)]  # fmt: skip
    sentences = [Sentence(id=i, text=w.text, start=w.start, end=w.end, word_ids=[i])
                 for i, w in enumerate(words)]  # fmt: skip
    return Transcript(provider="t", language="it", duration=n * seconds, words=words,
                      sentences=sentences)  # fmt: skip


def _draft(start: int, end: int, type_: str = "tutorial", **kw: Any) -> dict[str, Any]:
    base = {
        "start_sentence_id": start, "end_sentence_id": end, "type": type_,
        "title_it": "Titolo", "title_en": "Title",
        "description_it": "Descrizione.", "description_en": "Description.",
        "tags_it": ["a", "b", "c"], "tags_en": ["a", "b", "c"],
    }  # fmt: skip
    return {**base, **kw}


def _check(*drafts: dict[str, Any], transcript: Transcript | None = None) -> list[str]:
    parsed = [SegmentDraft.model_validate(d) for d in drafts]
    return violations(parsed, transcript or _transcript(), SETTINGS)


VALID = [_draft(0, 5, "intro"), _draft(6, 35, "tutorial"), _draft(36, 59, "concetti")]


def test_valid_partition() -> None:
    assert _check(*VALID) == []


@pytest.mark.parametrize(
    ("drafts", "fragment"),
    [
        ([], "nessun segmento"),
        ([_draft(0, 5, "intro"), _draft(8, 59, "concetti")], "buco"),
        ([_draft(0, 10, "intro"), _draft(8, 59, "concetti")], "sovrappone"),
        ([_draft(0, 30, "intro"), _draft(31, 50, "concetti")], "finali non sono coperte"),
        ([_draft(0, 70, "intro")], "inesistente"),
        ([_draft(0, 5, "intro"), _draft(20, 6, "altro"), _draft(21, 59, "altro")], "precede"),
        ([_draft(0, 59, "demo")], "tipo 'demo'"),
        ([_draft(0, 3, "tutorial"), _draft(4, 59, "altro")], "meno del minimo"),
        ([_draft(0, 59, "concetti")], None),  # 600 s: valid
        ([_draft(0, 59, "altro", title_it="")], "title_it"),
        ([_draft(0, 59, "altro", title_en="x" * 81)], "title_en"),
        ([_draft(0, 59, "altro", description_it="x" * 301)], "description_it"),
        ([_draft(0, 59, "altro", tags_en=["a", "b"])], "tags_en"),
        ([_draft(0, 59, "altro", tags_it=[str(i) for i in range(9)])], "tags_it"),
    ],
)
def test_rules(drafts: list[dict[str, Any]], fragment: str | None) -> None:
    problems = _check(*drafts)
    if fragment is None:
        assert problems == []
    else:
        assert any(fragment in p for p in problems), problems


def test_hard_max_and_target_warning() -> None:
    long = _transcript(n=100, seconds=10.0)  # 1000 s
    assert any("più del massimo" in p for p in _check(_draft(0, 99, "tutorial"), transcript=long))
    ok = [SegmentDraft.model_validate(_draft(0, 49, "tutorial")),
          SegmentDraft.model_validate(_draft(50, 99, "qa"))]  # fmt: skip
    assert violations(ok, long, SETTINGS) == []
    assert warnings(ok, long, SETTINGS) == [
        "segmento 1 ('tutorial') dura 500 s, oltre l'obiettivo di 360 s"
    ]


def test_non_exported_types_have_no_duration_limits() -> None:
    assert _check(_draft(0, 0, "altro"), _draft(1, 59, "qa")) == []


def test_parse_rejects_bad_json() -> None:
    assert parse("not json")[1][0].startswith("JSON non conforme")
    assert parse('{"segments": [{"type": "intro"}]}')[1]
    assert parse('{"other": []}')[1]


def test_prompt_lists_ids_times_and_limits() -> None:
    prompt = build_prompt(_transcript(n=8), SETTINGS)
    assert "[0] 00:00 parola0." in prompt and "[7] 01:10 parola7." in prompt
    assert "tutorial, concetti" in prompt and "tra 60 e 900 secondi" in prompt
    assert JSON_SCHEMA["properties"]["segments"]["items"]["properties"]["type"]["enum"] == [
        "intro", "qa", "tutorial", "concetti", "altro"
    ]  # fmt: skip


class ScriptedLlm:
    name = "scripted"
    model = "scripted-1"

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def complete(self, prompt: str, *, system: str | None = None,
                 json_schema: dict[str, Any] | None = None) -> LlmResponse:  # fmt: skip
        assert system and "intro" in system and json_schema is JSON_SCHEMA
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        text = answer if isinstance(answer, str) else json.dumps({"segments": answer})
        return LlmResponse(text=text, cost_usd=0.01)


def test_repaired_on_second_answer() -> None:
    llm = ScriptedLlm([_draft(0, 5, "intro"), _draft(8, 59, "concetti")], VALID)
    result, cost = segment(_transcript(), SETTINGS, llm)
    assert cost == pytest.approx(0.02)
    assert "buco" in llm.prompts[1] and "La tua risposta precedente" in llm.prompts[1]
    assert [(s.type, s.pillola) for s in result.segments] == [
        ("intro", None), ("tutorial", 1), ("concetti", 2)
    ]  # fmt: skip
    tutorial = result.segments[1]
    assert (tutorial.start, tutorial.end) == (60.0, 360.0)  # sentence boundaries (criterion 4)
    assert (result.provider, result.model) == ("scripted", "scripted-1")


def test_fails_after_three_invalid_answers() -> None:
    llm = ScriptedLlm("garbage", [_draft(0, 3, "tutorial")], [_draft(0, 3, "tutorial")])
    with pytest.raises(StepFailed, match="dopo 3 tentativi.*meno del minimo"):
        segment(_transcript(), SETTINGS, llm)
    assert len(llm.prompts) == 3


def test_tags_are_normalized_and_artifact_roundtrips(tmp_path: Any) -> None:
    drafts = [_draft(0, 59, "concetti", tags_it=[" Quicksight ", "Report", "", "Member Web"])]
    result, _ = segment(_transcript(), SETTINGS, ScriptedLlm(drafts))
    assert result.segments[0].tags_it == ["quicksight", "report", "member web"]
    result.save(tmp_path / "segments.json")
    assert Segments.load(tmp_path / "segments.json").pillole[0].pillola == 1


def test_empty_transcript_fails() -> None:
    empty = Transcript(provider="t", language="it", duration=0, words=[], sentences=[])
    with pytest.raises(StepFailed, match="non contiene frasi"):
        segment(empty, SETTINGS, ScriptedLlm())
