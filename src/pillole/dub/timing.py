"""Align each English clip to the start of its Italian sentence (SPEC-dub step 3).

Times in an item are pill-local source times (0 = start of the pill's source cut). Output times
are source times plus the freezes inserted earlier in the pill.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, Field

from pillole.core.artifacts import Artifact

EPS = 1e-6


class TimelineItem(BaseModel):
    sentence_id: int
    src_start: float  # source time (absolute, seconds) where the Italian sentence starts
    src_end: float
    text_en: str
    clip: str  # path relative to the workspace
    clip_duration: float
    stretch: float  # playback speed-up (1.0 = none)
    freeze_after: float  # seconds of frozen video inserted at src_end
    out_start: float  # where the English clip starts in the pill (output time)


class PillTimeline(BaseModel):
    segment_id: int
    pillola: int
    src_start: float  # source range of the pill (cut, with pads)
    src_end: float
    items: list[TimelineItem]

    @property
    def total_freeze(self) -> float:
        return sum(i.freeze_after for i in self.items)

    @property
    def freezes(self) -> list[tuple[float, float]]:
        """(source time, seconds) of each freeze, for render."""
        return [(i.src_end, i.freeze_after) for i in self.items if i.freeze_after > EPS]

    @property
    def output_duration(self) -> float:
        return self.src_end - self.src_start + self.total_freeze


class Timeline(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    pills: list[PillTimeline] = Field(default_factory=list)

    def pill(self, pillola: int) -> PillTimeline | None:
        return next((p for p in self.pills if p.pillola == pillola), None)


def plan_item(clip_duration: float, avail: float, max_stretch: float) -> tuple[float, float]:
    """(stretch, freeze_after) for a clip that must fit `avail` seconds."""
    if avail <= EPS:
        return 1 + max_stretch, clip_duration / (1 + max_stretch)
    if clip_duration <= avail:
        return 1.0, 0.0
    if clip_duration / avail <= 1 + max_stretch:
        return clip_duration / avail, 0.0
    stretch = 1 + max_stretch
    return stretch, clip_duration / stretch - avail


def plan_pill(
    *,
    segment_id: int,
    pillola: int,
    cut_start: float,
    cut_end: float,
    sentences: list[tuple[int, float, float, str, str, float]],
    max_stretch: float,
) -> PillTimeline:
    """`sentences`: (id, src_start, src_end, text_en, clip, clip_duration), in order."""
    items: list[TimelineItem] = []
    frozen = 0.0
    for k, (sid, start, end, text, clip, duration) in enumerate(sentences):
        nxt = sentences[k + 1][1] if k + 1 < len(sentences) else cut_end
        # a freeze goes at the end of the Italian sentence, so it can only fill what the
        # English clip still needs after the next sentence would have started
        stretch, freeze = plan_item(duration, nxt - start, max_stretch)
        items.append(TimelineItem(
            sentence_id=sid, src_start=start, src_end=end, text_en=text, clip=clip,
            clip_duration=round(duration, 3), stretch=round(stretch, 4),
            freeze_after=round(freeze, 3), out_start=round(start - cut_start + frozen, 3),
        ))  # fmt: skip
        frozen += round(freeze, 3)
    return PillTimeline(segment_id=segment_id, pillola=pillola, src_start=cut_start,
                        src_end=cut_end, items=items)  # fmt: skip
