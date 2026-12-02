"""One pass per clip: ffmpeg decodes at constant fps → Python frame filter → ffmpeg encodes.

Decoding through the `fps` filter resamples variable-frame-rate recordings, so output frame k
always shows source time `start + k / fps`; the frame filter (blur) works in that source time.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import numpy as np

from pillole.core.config import RenderSettings

FrameFilter = Callable[[np.ndarray, float], np.ndarray]
FALLBACK_FPS = 30.0


class RenderError(Exception):
    """ffmpeg failed while rendering a clip."""


def even(n: int) -> int:
    return n - (n % 2)


def _tail(path: Path) -> str:
    return path.read_text(errors="replace").strip()[-500:]


def render_clip(
    video: Path,
    start: float,
    end: float,
    out: Path,
    *,
    fps: float,
    width: int,
    height: int,
    settings: RenderSettings,
    has_audio: bool,
    frame_filter: FrameFilter | None = None,
) -> None:
    """Write [start, end) of `video` to `out` (H.264 + AAC, faststart), atomically."""
    if shutil.which("ffmpeg") is None:
        raise RenderError("ffmpeg non trovato.")
    fps = fps if 0 < fps <= 120 else FALLBACK_FPS
    w, h = even(width), even(height)
    duration = end - start
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.tmp.mp4")

    decode = [
        "ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{duration:.3f}",
        "-an", "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]  # fmt: skip
    if has_audio:
        audio = ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(video)]
    else:
        audio = ["-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    encode = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
        *audio, "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", settings.preset, "-crf", str(settings.crf),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", settings.audio_bitrate,
        "-movflags", "+faststart", "-t", f"{duration:.3f}", str(tmp),
    ]  # fmt: skip

    frame_bytes = w * h * 3
    with tempfile.TemporaryDirectory() as logs:
        dec_log, enc_log = Path(logs) / "decode.log", Path(logs) / "encode.log"
        with dec_log.open("wb") as dlog, enc_log.open("wb") as elog:
            dec = subprocess.Popen(decode, stdout=subprocess.PIPE, stderr=dlog)
            enc = subprocess.Popen(encode, stdin=subprocess.PIPE, stderr=elog)
            assert dec.stdout is not None and enc.stdin is not None
            try:
                k = 0
                while chunk := dec.stdout.read(frame_bytes):
                    if len(chunk) < frame_bytes:
                        break
                    if frame_filter is not None:
                        frame = np.frombuffer(chunk, np.uint8).reshape(h, w, 3).copy()
                        chunk = frame_filter(frame, start + k / fps).tobytes()
                    enc.stdin.write(chunk)
                    k += 1
            except BrokenPipeError:
                pass
            except BaseException:
                dec.kill()
                enc.kill()
                dec.wait()
                enc.wait()
                tmp.unlink(missing_ok=True)
                raise
            finally:
                if not enc.stdin.closed:
                    enc.stdin.close()
            dec_rc, enc_rc = dec.wait(), enc.wait()
        if dec_rc != 0 or enc_rc != 0 or k == 0:
            tmp.unlink(missing_ok=True)
            detail = _tail(dec_log) or _tail(enc_log) or "nessun fotogramma decodificato"
            raise RenderError(f"render di {out.name} fallito: {detail}")
    os.replace(tmp, out)
