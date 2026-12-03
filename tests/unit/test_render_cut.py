import pytest

from pillole.core.config import RenderSettings
from pillole.render.cut import plan_cuts
from pillole.render.naming import OUTPUT_NAME, output_name, slugify
from pillole.segment.model import Segment, Segments
from pillole.transcribe.model import Sentence, Transcript, TranscriptWord


def _transcript() -> Transcript:
    spans = [(1.0, 5.0), (5.1, 9.0), (12.0, 20.0), (20.05, 30.0)]
    words = [TranscriptWord(id=i, text="x.", start=s, end=e) for i, (s, e) in enumerate(spans)]
    sentences = [Sentence(id=i, text="x.", start=s, end=e, word_ids=[i])
                 for i, (s, e) in enumerate(spans)]  # fmt: skip
    return Transcript(provider="t", language="it", duration=31, words=words, sentences=sentences)


def _seg(id_: int, a: int, b: int, pillola: int | None, t: Transcript) -> Segment:
    return Segment(
        id=id_, type="tutorial" if pillola else "altro", start_sentence_id=a, end_sentence_id=b,
        start=t.sentences[a].start, end=t.sentences[b].end, pillola=pillola,
        title_it="T", title_en="T", description_it="D", description_en="D",
        tags_it=["a", "b", "c"], tags_en=["a", "b", "c"],
    )  # fmt: skip


def test_pads_are_clamped_to_neighbouring_speech_and_video_bounds() -> None:
    t = _transcript()
    segs = Segments(provider="x", model="x", segments=[
        _seg(1, 0, 0, None, t), _seg(2, 1, 2, 1, t), _seg(3, 3, 3, 2, t)
    ])  # fmt: skip
    cuts = plan_cuts(segs, t, 30.2, RenderSettings())
    assert [c.pillola for c in cuts] == [1, 2]
    first, last = cuts
    assert first.start == pytest.approx(5.0)  # pad 0.2 would cut into sentence 0 (ends at 5.0)
    assert first.end == pytest.approx(20.05)  # stops where the next sentence starts
    assert last.start == pytest.approx(20.0)  # clamped to previous sentence end
    assert last.end == pytest.approx(30.2)  # clamped to video duration
    wide = plan_cuts(segs, t, 60, RenderSettings(pad_before=0, pad_after=0))
    assert (wide[0].start, wide[0].end) == (5.1, 20.0)


def test_slug_and_names() -> None:
    assert slugify("Come accedere a Quicksight da Member Web!") == (
        "come-accedere-a-quicksight-da-member-web"
    )
    assert slugify("Perché è così? Città & più") == "perche-e-cosi-citta-piu"
    assert slugify("???") == "pillola"
    assert len(slugify("parola " * 30)) <= 50
    # titles from the first real run: shortened at a word boundary, no dangling "e"
    assert slugify("Come modificare la cancel policy e allinearla sulla tariffa") == (
        "come-modificare-la-cancel-policy-e-allinearla"
    )
    assert slugify("Nuova logica dei piani tariffari con OPERA Cloud e Member Web") == (
        "nuova-logica-dei-piani-tariffari-con-opera-cloud"
    )
    assert slugify("x" * 80) == "x" * 50  # one long word is still cut
    name = output_name(3, "Tariffe e prezzi", "en")
    assert name == "03_tariffe-e-prezzi_en.mp4" and OUTPUT_NAME.match(name)
