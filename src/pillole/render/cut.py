"""Source time ranges of each pill, padded without spilling into neighbouring speech."""

from __future__ import annotations

from dataclasses import dataclass

from pillole.core.config import RenderSettings
from pillole.segment.model import Segment, Segments
from pillole.transcribe.model import Transcript


@dataclass(frozen=True)
class Cut:
    segment: Segment
    start: float
    end: float

    @property
    def pillola(self) -> int:
        assert self.segment.pillola is not None
        return self.segment.pillola

    @property
    def duration(self) -> float:
        return self.end - self.start


def plan_cuts(
    segments: Segments, transcript: Transcript, source_duration: float, settings: RenderSettings
) -> list[Cut]:
    sentences = transcript.sentences
    cuts = []
    for seg in segments.pillole:
        floor = sentences[seg.start_sentence_id - 1].end if seg.start_sentence_id > 0 else 0.0
        nxt = seg.end_sentence_id + 1
        ceiling = sentences[nxt].start if nxt < len(sentences) else source_duration
        start = max(seg.start - settings.pad_before, floor, 0.0)
        end = min(seg.end + settings.pad_after, ceiling, source_duration)
        cuts.append(Cut(segment=seg, start=start, end=max(end, start)))
    return cuts
