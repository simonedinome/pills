import random

import pytest

from pillole.dub.timing import Timeline, plan_item, plan_pill


@pytest.mark.parametrize(
    ("duration", "avail", "expected"),
    [
        (2.0, 3.0, (1.0, 0.0)),  # fits: silence after
        (3.3, 3.0, (1.1, 0.0)),  # 10% faster
        (3.45, 3.0, (1.15, 0.0)),  # exactly the limit
        (4.6, 3.0, (1.15, 1.0)),  # 4.6/1.15 = 4.0 → 1 s of frozen video
        (1.0, 0.0, (1.15, 1.0 / 1.15)),  # no room at all
    ],
)
def test_plan_item(duration: float, avail: float, expected: tuple[float, float]) -> None:
    stretch, freeze = plan_item(duration, avail, 0.15)
    assert (stretch, freeze) == pytest.approx(expected)


def test_freezes_shift_later_sentences() -> None:
    pill = plan_pill(segment_id=2, pillola=1, cut_start=10.0, cut_end=30.0, max_stretch=0.15,
                     sentences=[(1, 10.2, 13.0, "a", "c1", 4.6),   # avail 3.0 → freeze 1.0
                                (2, 13.2, 16.0, "b", "c2", 2.0),   # fits
                                (3, 20.0, 29.0, "c", "c3", 12.0)])  # freeze ~0.43  # fmt: skip
    a, b, c = pill.items
    assert (a.out_start, b.out_start) == pytest.approx((0.2, 3.2 + 1.0))
    assert c.out_start == pytest.approx(10.0 + 1.0)
    assert pill.freezes == [(13.0, 1.0), (29.0, pytest.approx(0.435, abs=1e-3))]
    assert pill.output_duration == pytest.approx(20.0 + 1.0 + 0.435, abs=1e-3)


@pytest.mark.parametrize("seed", range(100))
def test_spec_criteria_hold_for_random_pills(seed: int) -> None:
    """SPEC-dub 1: each EN sentence starts within 0.3 s of its IT sentence, net of earlier
    freezes; 2: no sentence is sped up beyond max_stretch; clips never overlap."""
    rng = random.Random(seed)
    t, sentences = 5.0, []
    for k in range(rng.randint(1, 40)):
        length = rng.uniform(0.5, 8)
        sentences.append((k, t, t + length, "x", f"c{k}", length * rng.uniform(0.6, 1.8)))
        t += length + rng.choice([0.1, 0.4, 1.2])
    pill = plan_pill(segment_id=1, pillola=1, cut_start=4.8, cut_end=t, max_stretch=0.15,
                     sentences=sentences)  # fmt: skip
    frozen = 0.0
    for item in pill.items:
        assert item.out_start == pytest.approx(item.src_start - 4.8 + frozen, abs=0.3)
        assert 1.0 <= item.stretch <= 1.15 + 1e-6
        frozen += item.freeze_after
    for a, b in zip(pill.items, pill.items[1:], strict=False):
        assert a.out_start + a.clip_duration / a.stretch <= b.out_start + 2e-3


def test_timeline_roundtrip(tmp_path: object) -> None:
    from pathlib import Path

    pill = plan_pill(segment_id=1, pillola=3, cut_start=0, cut_end=5, max_stretch=0.15,
                     sentences=[(0, 0.5, 4.0, "Hi.", "dub/clips/x.wav", 2.0)])  # fmt: skip
    path = Path(str(tmp_path)) / "timeline.json"
    Timeline(pills=[pill]).save(path)
    assert Timeline.load(path).pill(3) == pill and Timeline.load(path).pill(1) is None
