import random

import pytest
from pydantic import ValidationError

from pillole.core.protocols import Transcription, Word
from pillole.transcribe.model import Transcript, invariant_violations
from pillole.transcribe.normalize import (
    MAX_SENTENCE_SECONDS,
    build_transcript,
    clean_words,
    split_sentences,
)


def _raw(words: list[tuple[str, float, float]], duration: float = 0.0) -> Transcription:
    return Transcription(
        provider="test",
        language="it",
        duration=duration,
        words=[Word(text=t, start=s, end=e) for t, s, e in words],
    )


def _texts(t: Transcript) -> list[str]:
    return [s.text for s in t.sentences]


def test_sentences_from_punctuation() -> None:
    t = build_transcript(
        _raw([("Buongiorno", 1.2, 1.74), ("a", 1.8, 1.9), ("tutti.", 1.95, 2.31),
              ("Oggi", 2.5, 2.8), ("vediamo", 2.85, 3.2), ("le", 3.25, 3.3),
              ("tariffe?", 3.35, 3.9)])
    )  # fmt: skip
    assert _texts(t) == ["Buongiorno a tutti.", "Oggi vediamo le tariffe?"]
    s0 = t.sentences[0]
    assert (s0.start, s0.end, s0.word_ids) == (1.2, 2.31, [0, 1, 2])


def test_sentences_break_on_long_pause_when_both_pieces_are_long() -> None:
    t = build_transcript(
        _raw([("apriamo", 0.0, 0.5), ("il", 0.6, 0.7), ("menu", 0.75, 1.0),
              ("principale", 1.1, 1.6), ("poi", 2.5, 2.7), ("clicchiamo", 2.8, 3.3),
              ("qui", 3.35, 3.6), ("sotto", 3.7, 4.1)])
    )  # fmt: skip
    assert _texts(t) == ["apriamo il menu principale", "poi clicchiamo qui sotto"]


def test_short_pause_fragments_merge_into_neighbours() -> None:
    """Live Gemini run: hesitation pauses produced a sentence made of just "e"."""
    t = build_transcript(
        _raw([("troveremo", 19.2, 19.8), ("la", 19.9, 20.0), ("voce", 20.1, 20.5),
              ("Reports", 20.6, 21.3), ("e", 22.4, 22.8),
              ("schiacciando", 23.6, 24.3), ("su", 24.4, 24.5), ("Reports", 24.6, 25.4)])
    )  # fmt: skip
    assert _texts(t) == ["troveremo la voce Reports e", "schiacciando su Reports"]


def test_punctuation_breaks_are_kept_even_when_short() -> None:
    t = build_transcript(_raw([("Sì.", 0.0, 0.3), ("Allora", 2.0, 2.4), ("vediamo.", 2.5, 3.0)]))
    assert _texts(t) == ["Sì.", "Allora vediamo."]


def test_abbreviations_and_closing_quotes() -> None:
    t = build_transcript(
        _raw([("Il", 0, 0.1), ("dott.", 0.2, 0.5), ("Rossi", 0.6, 0.9), ("dice", 1.0, 1.2),
              ("«ciao.»", 1.3, 1.6), ("Poi", 1.7, 1.9), ("basta", 2.0, 2.3)])
    )  # fmt: skip
    assert _texts(t) == ["Il dott. Rossi dice «ciao.»", "Poi basta"]


def test_overlong_sentence_is_split_at_largest_gap() -> None:
    words = [Word(text=f"w{i}", start=i * 0.5, end=i * 0.5 + 0.4) for i in range(100)]
    words[60] = Word(text="w60", start=30.6, end=30.9)  # gap 0.6 s before it, largest
    groups = split_sentences(words)
    assert len(groups) >= 2
    assert groups[0][-1] == 59
    for g in groups:
        assert words[g[-1]].end - words[g[0]].start <= MAX_SENTENCE_SECONDS


def test_clean_words_fixes_overlaps_empties_order_and_clamps() -> None:
    cleaned = clean_words(
        [Word(text=" b ", start=1.0, end=1.5), Word(text="a", start=0.0, end=1.2),
         Word(text="  ", start=2.0, end=2.1), Word(text="c", start=9.0, end=12.0)],
        duration=10.0,
    )  # fmt: skip
    assert [(w.text, w.start, w.end) for w in cleaned] == [
        ("a", 0.0, 1.2), ("b", 1.2, 1.5), ("c", 9.0, 10.0)
    ]  # fmt: skip


def test_empty_transcription() -> None:
    t = build_transcript(_raw([], duration=5.0))
    assert t.words == [] and t.sentences == [] and t.duration == 5.0


@pytest.mark.parametrize("seed", range(50))
def test_invariants_hold_for_noisy_provider_output(seed: int) -> None:
    """Property-style: random jittered, overlapping, punctuated words always normalize cleanly."""
    rng = random.Random(seed)
    words, t = [], 0.0
    for _ in range(rng.randint(1, 400)):
        t += rng.uniform(-0.2, 1.2)
        start = max(0.0, t)
        text = rng.choice(["ciao", "prenotazione", "tariffa.", "ok?", "dott.", "e", " ", "…"])
        words.append((text, start, start + rng.uniform(0, 0.6)))
    rng.shuffle(words)
    transcript = build_transcript(_raw(words, duration=rng.uniform(0, t + 1)))
    assert invariant_violations(transcript) == []
    assert all(w.end <= transcript.duration for w in transcript.words)


def test_validator_rejects_broken_artifact() -> None:
    good = build_transcript(_raw([("a.", 0, 1), ("b", 1.5, 2)]))
    data = good.model_dump()
    data["words"][1]["start"] = 0.5  # overlaps word 0
    with pytest.raises(ValidationError, match="overlaps"):
        Transcript.model_validate(data)
    data = good.model_dump()
    data["sentences"] = data["sentences"][:1]
    with pytest.raises(ValidationError, match="cover"):
        Transcript.model_validate(data)
