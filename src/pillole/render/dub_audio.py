"""English soundtrack of a pill: each clip, sped up if needed, placed at its output time."""

from __future__ import annotations

import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from pillole.core.artifacts import atomic_write_bytes
from pillole.dub.timing import PillTimeline

RATE = 48_000


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as handle:
        if handle.getframerate() != RATE or handle.getnchannels() != 1:
            raise ValueError(f"{path}: atteso WAV mono {RATE} Hz")
        return np.frombuffer(handle.readframes(handle.getnframes()), "<i2").astype(np.float32)


def _sped_up(path: Path, stretch: float) -> np.ndarray:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "fast.wav"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-af", f"atempo={stretch:.4f}",
               "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(out)]  # fmt: skip
        subprocess.run(cmd, check=True, capture_output=True)
        return _read(out)


def build_track(pill: PillTimeline, workspace_dir: Path, out: Path) -> float:
    """Write the pill's EN track (mono 48 kHz WAV) and return its duration in seconds."""
    total = round(pill.output_duration * RATE)
    track = np.zeros(total, np.float32)
    for item in pill.items:
        clip = workspace_dir / item.clip
        samples = _sped_up(clip, item.stretch) if item.stretch > 1.0001 else _read(clip)
        at = round(item.out_start * RATE)
        end = min(total, at + len(samples))
        if end > at:
            track[at:end] += samples[: end - at]
    pcm = np.clip(track, -32768, 32767).astype("<i2")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_wav = Path(tmp) / "track.wav"
        with wave.open(str(tmp_wav), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes(pcm.tobytes())
        atomic_write_bytes(out, tmp_wav.read_bytes())
    return total / RATE
