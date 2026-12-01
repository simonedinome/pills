from pathlib import Path

import pytest

from pillole.core.probe import ProbeError, SourceInfo, _parse, probe


def test_probe_sample_video(sample_video: Path) -> None:
    info = probe(sample_video)
    assert (info.width, info.height) == (320, 240)
    assert info.fps == pytest.approx(25)
    assert info.duration == pytest.approx(3, abs=0.1)
    assert info.audio_codec == "aac"


def test_probe_roundtrip(sample_video: Path, tmp_path: Path) -> None:
    info = probe(sample_video)
    info.save(tmp_path / "source.json")
    assert SourceInfo.load(tmp_path / "source.json") == info


def test_probe_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ProbeError, match="non trovato"):
        probe(tmp_path / "missing.mp4")


def test_probe_not_a_video(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.mp4"
    bogus.write_text("not a video")
    with pytest.raises(ProbeError):
        probe(bogus)


def test_parse_ntsc_rate_and_no_audio(tmp_path: Path) -> None:
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    data = {
        "format": {"duration": "10.5"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
             "avg_frame_rate": "0/0", "r_frame_rate": "30000/1001"},
        ],
    }  # fmt: skip
    info = _parse(f, data)
    assert info.fps == pytest.approx(29.97, abs=0.01)
    assert info.audio_codec is None


def test_parse_without_video_stream(tmp_path: Path) -> None:
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    with pytest.raises(ProbeError, match="traccia video"):
        _parse(f, {"format": {"duration": "1"}, "streams": [{"codec_type": "audio"}]})
