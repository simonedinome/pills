"""T27: freeze frames and the EN soundtrack in render_clip."""

import json
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from pillole.core.config import RenderSettings
from pillole.core.probe import probe
from pillole.dub.timing import plan_pill
from pillole.render.dub_audio import RATE, build_track
from pillole.render.encode import render_clip


def _streams(path: Path) -> dict[str, dict[str, str]]:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                          "stream=codec_type,duration,nb_read_frames", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


def _tone(path: Path, seconds: float) -> None:
    n = round(seconds * RATE)
    pcm = (np.sin(2 * np.pi * 440 * np.arange(n) / RATE) * 8000).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def test_en_track_places_and_speeds_up_clips(tmp_path: Path) -> None:
    _tone(tmp_path / "a.wav", 1.0)
    _tone(tmp_path / "b.wav", 1.1)
    pill = plan_pill(segment_id=1, pillola=1, cut_start=0.0, cut_end=2.5, max_stretch=0.15,
                     sentences=[(0, 0.5, 1.4, "a", "a.wav", 1.0),
                                (1, 1.5, 2.4, "b", "b.wav", 1.1)])  # fmt: skip
    assert pill.items[0].stretch == 1.0 and pill.items[1].stretch > 1.0
    seconds = build_track(pill, tmp_path, tmp_path / "en.wav")
    assert seconds == pytest.approx(2.5)
    with wave.open(str(tmp_path / "en.wav")) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), "<i2")
    loud = np.flatnonzero(np.abs(pcm) > 1000) / RATE
    assert loud[0] == pytest.approx(0.5, abs=0.01)  # first clip starts with its IT sentence
    assert pcm[int(0.2 * RATE) : int(0.45 * RATE)].max() < 100  # silence before it
    assert loud[-1] < 2.5 + 0.02  # second clip sped up to end by the pill end


def test_freezes_lengthen_the_video_and_take_the_new_audio(
    sample_video: Path, tmp_path: Path
) -> None:
    info = probe(sample_video)
    audio = tmp_path / "en.wav"
    _tone(audio, 2.5)  # 2.0 s range + 0.5 s of freeze
    out = tmp_path / "01_x_en.mp4"
    render_clip(sample_video, 0.5, 2.5, out, fps=info.fps, width=info.width, height=info.height,
                settings=RenderSettings(preset="ultrafast"), has_audio=True, audio=audio,
                freezes=[(1.0, 0.5)])  # fmt: skip
    s = _streams(out)
    assert int(s["video"]["nb_read_frames"]) == 2.0 * 25 + round(0.5 * 25)
    assert float(s["video"]["duration"]) == pytest.approx(2.5, abs=0.04)
    assert float(s["audio"]["duration"]) == pytest.approx(2.5, abs=0.05)
    select = "select=between(n\\,13\\,25)"
    frames = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", select, "-vsync",
                             "0", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"],
                            capture_output=True, check=True).stdout  # fmt: skip
    size = info.width * info.height
    held = [frames[i * size : (i + 1) * size] for i in range(len(frames) // size)]
    assert len({np.frombuffer(f, np.uint8).mean().round(1) for f in held}) <= 2  # frozen
