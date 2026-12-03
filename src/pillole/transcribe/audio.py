"""Audio extraction and slicing with ffmpeg."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SAMPLE_RATE = 16_000


class AudioError(Exception):
    """ffmpeg failed or is missing."""


def _ffmpeg(args: list[str], out: Path) -> None:
    if shutil.which("ffmpeg") is None:
        raise AudioError("ffmpeg non trovato: installalo per estrarre l'audio.")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.part{out.suffix}")
    cmd = ["ffmpeg", "-v", "error", "-y", *args, str(tmp)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise AudioError(f"ffmpeg non riesce a elaborare l'audio: {result.stderr.strip()}")
    os.replace(tmp, out)


def extract_audio(video: Path, out: Path) -> Path:
    """Write the video's audio as mono 16 kHz FLAC."""
    _ffmpeg(["-i", str(video), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "flac"], out)
    return out


def slice_audio(audio: Path, start: float, duration: float, out: Path) -> Path:
    """Write `duration` seconds of `audio` from `start` (sample-accurate re-encode)."""
    _ffmpeg(["-i", str(audio), "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-c:a", "flac"], out)
    return out


def audio_duration(path: Path) -> float:
    """Duration in seconds of an audio file, via ffprobe."""
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    cmd.append(str(path))
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise AudioError(f"Durata audio non leggibile per {path}: {result.stderr.strip()}") from exc
