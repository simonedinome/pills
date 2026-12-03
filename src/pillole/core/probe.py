"""Video probing via ffprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from pillole.core.artifacts import Artifact


class ProbeError(Exception):
    """The source video cannot be read."""


class SourceInfo(Artifact):
    path: str
    size_bytes: int
    duration: float
    fps: float
    width: int
    height: int
    video_codec: str
    audio_codec: str | None


def probe(video: Path) -> SourceInfo:
    if not video.is_file():
        raise ProbeError(f"Video non trovato: {video}")
    if shutil.which("ffprobe") is None:
        raise ProbeError("ffprobe non trovato: installa ffmpeg.")
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(video),
    ]  # fmt: skip
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ProbeError(f"ffprobe non riesce a leggere {video}: {result.stderr.strip()}")
    return _parse(video, json.loads(result.stdout))


def _parse(video: Path, data: dict[str, Any]) -> SourceInfo:
    streams: list[dict[str, Any]] = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise ProbeError(f"Nessuna traccia video in {video}")
    duration = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    if duration <= 0:
        raise ProbeError(f"Durata non determinabile per {video}")
    return SourceInfo(
        path=str(video),
        size_bytes=video.stat().st_size,
        duration=duration,
        fps=_rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")),
        width=int(v["width"]),
        height=int(v["height"]),
        video_codec=str(v.get("codec_name", "")),
        audio_codec=str(a["codec_name"]) if a else None,
    )


def _rate(value: str | None) -> float:
    if not value or value in ("0/0", "0"):
        return 0.0
    return float(Fraction(value))
