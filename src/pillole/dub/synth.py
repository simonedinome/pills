"""TTS for every sentence: cached clips (hash of text, voice, model), trimmed, 4 in parallel."""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import tempfile
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from pillole.core.protocols import Synthesizer

log = logging.getLogger(__name__)

WORKERS = 4
CLIP_RATE = 48_000
_EDGE = "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05"
TRIM = f"{_EDGE},areverse,{_EDGE},areverse"


@dataclass(frozen=True)
class Clip:
    path: Path
    duration: float


def clip_name(text: str, synth: Synthesizer) -> str:
    key = "\n".join([synth.name, str(getattr(synth, "model", "")),
                     str(getattr(synth, "voice", "")), text])  # fmt: skip
    return hashlib.sha256(key.encode()).hexdigest()[:20] + ".wav"


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def trim_to_clip(raw: Path, out: Path) -> None:
    """Trim leading/trailing silence and normalise to 48 kHz mono 16-bit, atomically."""
    tmp = out.with_name(f".{out.name}.tmp.wav")
    for audio_filter in (TRIM, "anull"):  # an all-silent clip would trim to nothing
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", audio_filter,
               "-ar", str(CLIP_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(tmp)]  # fmt: skip
        subprocess.run(cmd, check=True, capture_output=True)
        if wav_seconds(tmp) > 0.05:
            break
    os.replace(tmp, out)


def synthesize_all(
    texts: dict[int, str], synth: Synthesizer, clips_dir: Path,
    on_clip: Callable[[], None] | None = None,
) -> tuple[dict[int, Clip], float]:  # fmt: skip
    """One clip per sentence id; existing clips are reused (resume after interruption).

    `on_clip` is called once per sentence, reused clips included (progress reporting).
    """
    clips_dir.mkdir(parents=True, exist_ok=True)
    names = {sid: clip_name(text, synth) for sid, text in texts.items()}
    todo = {name: texts[sid] for sid, name in names.items() if not (clips_dir / name).exists()}
    cost = 0.0
    if on_clip is not None:
        for _ in range(len(names) - len(todo)):
            on_clip()

    def make(item: tuple[str, str]) -> float:
        name, text = item
        with tempfile.TemporaryDirectory(dir=clips_dir) as tmp:
            raw = Path(tmp) / "raw.wav"
            result = synth.synthesize(text, raw)
            trim_to_clip(raw, clips_dir / name)
        if on_clip is not None:
            on_clip()
        return result.cost_usd

    if todo:
        log.info("dub: sintesi di %d frasi (%d già pronte)", len(todo), len(names) - len(todo))
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            cost = sum(pool.map(make, todo.items()))
    clips = {sid: Clip(clips_dir / n, wav_seconds(clips_dir / n)) for sid, n in names.items()}
    return clips, cost
