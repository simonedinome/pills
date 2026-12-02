import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from pillole.core.config import RenderSettings
from pillole.core.probe import probe
from pillole.render.encode import RenderError, render_clip


def _streams(path: Path) -> dict[str, dict[str, str]]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,pix_fmt,duration,nb_frames,width,height", "-of", "json",
         str(path)], capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


def _render(src: Path, out: Path, start: float, end: float, **kw: object) -> None:
    info = probe(src)
    render_clip(src, start, end, out, fps=info.fps, width=info.width, height=info.height,
                settings=RenderSettings(preset="ultrafast"),
                has_audio=info.audio_codec is not None, **kw)  # type: ignore[arg-type]  # fmt: skip


def test_clip_is_frame_accurate_synced_and_faststart(sample_video: Path, tmp_path: Path) -> None:
    out = tmp_path / "01_x_it.mp4"
    _render(sample_video, out, 0.52, 2.48)
    s = _streams(out)
    assert s["video"]["codec_name"] == "h264" and s["video"]["pix_fmt"] == "yuv420p"
    assert s["audio"]["codec_name"] == "aac"
    frame = 1 / 25
    assert float(s["video"]["duration"]) == pytest.approx(1.96, abs=frame)
    assert float(s["audio"]["duration"]) == pytest.approx(float(s["video"]["duration"]), abs=frame)
    head = out.read_bytes()[:200_000]
    assert 0 <= head.find(b"moov") < head.find(b"mdat")  # faststart
    assert not list(tmp_path.glob(".*"))  # no temp file left


def test_frame_filter_gets_source_times_and_changes_pixels(
    sample_video: Path, tmp_path: Path
) -> None:
    seen: list[float] = []

    def black(frame: np.ndarray, t: float) -> np.ndarray:
        seen.append(t)
        frame[:] = 0
        return frame

    out = tmp_path / "black.mp4"
    _render(sample_video, out, 1.0, 2.0, frame_filter=black)
    assert seen[0] == pytest.approx(1.0) and seen[1] - seen[0] == pytest.approx(0.04)
    assert len(seen) == pytest.approx(25, abs=1)
    pixel = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-frames:v", "1", "-f",
                            "rawvideo", "-pix_fmt", "gray", "pipe:1"],
                           capture_output=True, check=True).stdout  # fmt: skip
    assert max(pixel) < 20


def test_source_without_audio_and_odd_size(tmp_path: Path) -> None:
    src = tmp_path / "odd.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc=size=321x241:rate=10:duration=2", "-c:v", "libx264", "-pix_fmt",
                    "yuv444p", str(src)], check=True)  # fmt: skip
    out = tmp_path / "out.mp4"
    _render(src, out, 0, 1.5)
    s = _streams(out)
    assert (int(s["video"]["width"]), int(s["video"]["height"])) == (320, 240)
    assert "audio" in s  # silent track added


def test_failure_leaves_no_output(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.mp4"
    bogus.write_text("not a video")
    out = tmp_path / "o.mp4"
    with pytest.raises(RenderError):
        render_clip(bogus, 0, 1, out, fps=25, width=320, height=240,
                    settings=RenderSettings(), has_audio=False)  # fmt: skip
    assert not out.exists() and not list(tmp_path.glob(".o*"))
