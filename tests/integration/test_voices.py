from pathlib import Path

import pytest
from typer.testing import CliRunner

from pillole.cli import app
from pillole.core.config import Settings
from pillole.core.protocols import Synthesis
from pillole.core.retry import ProviderError
from pillole.dub import voices as voices_mod
from pillole.dub.timing import Timeline, plan_pill
from pillole.dub.voices import FALLBACK_TEXT, compare_voices, sample_text


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("providers: {tts: fake}\n", encoding="utf-8")


def test_sample_text_comes_from_the_dub_or_falls_back(tmp_path: Path) -> None:
    path = tmp_path / "timeline.json"
    assert sample_text(path) == FALLBACK_TEXT
    pill = plan_pill(segment_id=1, pillola=1, cut_start=0, cut_end=9, max_stretch=0.15,
                     sentences=[(0, 0, 2, "First.", "c", 1), (1, 2, 4, "Second.", "c", 1),
                                (2, 4, 6, "Third.", "c", 1)])  # fmt: skip
    Timeline(pills=[pill]).save(path)
    assert sample_text(path) == "First. Second."


def test_cli_writes_one_file_per_voice(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["voci", "w1", "--voci", "Kore,Charon"])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in (tmp_path / "output/w1/voci").glob("*.wav")) == [
        "Charon.wav", "Kore.wav"
    ]  # fmt: skip
    assert FALLBACK_TEXT in result.output and "tts_voice" in result.output


def test_a_rejected_voice_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = voices_mod.registry.synthesizer

    def picky(settings: Settings, secrets: object = None) -> object:
        synth = real(settings, None)
        if settings.gemini.tts_voice == "NonEsiste":

            class Bad:
                name = "bad"

                def synthesize(self, text: str, out: Path) -> Synthesis:
                    raise ProviderError("HTTP 400: No matching speaker voice")

            return Bad()
        return synth

    monkeypatch.setattr(voices_mod.registry, "synthesizer", picky)
    results = compare_voices(Settings.load(), ["NonEsiste", "Kore"], "Hello there.",
                             tmp_path / "v")  # fmt: skip
    assert results[0].path is None and "No matching" in (results[0].error or "")
    assert results[1].path is not None and results[1].path.exists()
