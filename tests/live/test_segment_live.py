"""Opt-in: real LLM segmentation of a real transcript. `uv run pytest -m live -k segment`.

Needs PILLOLE_LIVE_TRANSCRIPT (a transcript.json from a previous run) and the LLM key.
"""

import os
from pathlib import Path

import pytest

from pillole.core import registry
from pillole.core.config import Secrets, Settings
from pillole.segment.segmenter import segment
from pillole.transcribe.model import Transcript

pytestmark = pytest.mark.live


def test_live_segmentation() -> None:
    source = os.environ.get("PILLOLE_LIVE_TRANSCRIPT")
    if not source:
        pytest.skip("PILLOLE_LIVE_TRANSCRIPT not set")
    if Secrets().gemini_api_key is None:
        pytest.skip("no Gemini key")
    transcript = Transcript.load(Path(source))
    settings = Settings.load(overrides={"providers": {"llm": "gemini"}})
    result, _ = segment(transcript, settings.segment, registry.llm(settings))
    assert result.segments[0].start_sentence_id == 0
    assert result.segments[-1].end_sentence_id == len(transcript.sentences) - 1
