"""OCR engines and the `blur/ocr.jsonl` cache (one line per analysed frame)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from pydantic import BaseModel

from pillole.core.artifacts import atomic_write_text
from pillole.core.config import ConfigError

OCR_SCHEMA_VERSION = 1
MIN_SCORE = 0.5


class OcrLine(BaseModel):
    text: str
    box: tuple[int, int, int, int]  # x1, y1, x2, y2 in source pixels
    score: float = 1.0


class OcrFrame(BaseModel):
    t: float
    lines: list[OcrLine]


class OcrEngine(Protocol):
    name: str

    def read(self, image: np.ndarray) -> list[OcrLine]: ...


class RapidOcrEngine:
    """PP-OCR models on ONNX Runtime (CPU); the models ship inside the `rapidocr` wheel."""

    name = "rapidocr"

    def __init__(self) -> None:
        self._engine: Any = None

    def read(self, image: np.ndarray) -> list[OcrLine]:
        if self._engine is None:
            import onnxruntime  # type: ignore[import-untyped]
            from rapidocr import RapidOCR

            onnxruntime.set_default_logger_severity(3)  # hide hardware-probe warnings on VMs
            self._engine = RapidOCR()
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)  # RapidOCR() resets it to INFO
        result = self._engine(image)
        if result.boxes is None:
            return []
        lines = []
        for quad, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
            if score < MIN_SCORE or not text.strip():
                continue
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            box = (int(min(xs)), int(min(ys)), int(np.ceil(max(xs))), int(np.ceil(max(ys))))
            lines.append(OcrLine(text=text.strip(), box=box, score=round(float(score), 3)))
        return lines


def make_engine(name: str) -> OcrEngine:
    if name == "rapidocr":
        return RapidOcrEngine()
    raise ConfigError(f"Motore OCR '{name}' non disponibile (disponibili: rapidocr).")


def write_cache(path: Path, engine: str, frames: Iterable[OcrFrame]) -> int:
    """Stream frames into `path` atomically; return how many frames were written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    count = 0
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            header = {"schema_version": OCR_SCHEMA_VERSION, "engine": engine}
            handle.write(json.dumps(header) + "\n")
            for frame in frames:
                handle.write(frame.model_dump_json() + "\n")
                count += 1
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return count


def video_signature(video: Path) -> dict[str, Any]:
    """Cheap identity of a video: size plus a hash of its first and last MiB."""
    size = video.stat().st_size
    h = hashlib.sha256()
    with video.open("rb") as handle:
        h.update(handle.read(1 << 20))
        handle.seek(max(0, size - (1 << 20)))
        h.update(handle.read(1 << 20))
    return {"size": size, "sha256_ends": h.hexdigest()}


def _header(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.loads(handle.readline())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def complete_cache_matches(path: Path, header: dict[str, Any]) -> bool:
    return path.exists() and _header(path) == header


class ResumableCache:
    """Append-only `ocr.partial.jsonl` that survives interruptions, finalised into `ocr.jsonl`.

    The header identifies engine, video and sampling settings; a partial file with another
    header is discarded. A torn last line (process killed mid-write) is dropped on resume.
    """

    SYNC_EVERY = 10

    def __init__(self, final: Path, header: dict[str, Any]) -> None:
        self.final = final
        self.partial = final.with_name(final.stem + ".partial.jsonl")
        self.header = {"schema_version": OCR_SCHEMA_VERSION, **header}
        self.frames: list[OcrFrame] = self._load()
        self._handle: Any = None
        self._pending = 0

    def _load(self) -> list[OcrFrame]:
        if _header(self.partial) != self.header:
            self.partial.unlink(missing_ok=True)
            return []
        frames: list[OcrFrame] = []
        good = 0
        with self.partial.open("rb") as handle:
            handle.readline()
            good = handle.tell()
            for raw in handle:
                try:
                    frames.append(OcrFrame.model_validate_json(raw))
                except ValueError:
                    break
                good = handle.tell()
        with self.partial.open("r+b") as handle:
            handle.truncate(good)
        return frames

    @property
    def last_t(self) -> float | None:
        return self.frames[-1].t if self.frames else None

    def append(self, frame: OcrFrame) -> None:
        if self._handle is None:
            self.partial.parent.mkdir(parents=True, exist_ok=True)
            fresh = not self.partial.exists()
            self._handle = self.partial.open("a", encoding="utf-8")
            if fresh:
                self._handle.write(json.dumps(self.header) + "\n")
        self._handle.write(frame.model_dump_json() + "\n")
        self.frames.append(frame)
        self._pending += 1
        if self._pending >= self.SYNC_EVERY:
            self._sync()

    def _sync(self) -> None:
        if self._handle is not None:
            self._handle.flush()
            os.fsync(self._handle.fileno())
        self._pending = 0

    def close(self) -> None:
        self._sync()
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def finish(self) -> None:
        """Write the complete cache atomically and remove the partial file."""
        self.close()
        write_cache_with_header(self.final, self.header, self.frames)
        self.partial.unlink(missing_ok=True)


def write_cache_with_header(path: Path, header: dict[str, Any], frames: list[OcrFrame]) -> None:
    lines = [json.dumps(header)] + [f.model_dump_json() for f in frames]
    atomic_write_text(path, "\n".join(lines) + "\n")


def read_cache(path: Path) -> Iterator[OcrFrame]:
    with path.open(encoding="utf-8") as handle:
        header = json.loads(handle.readline())
        if header.get("schema_version") != OCR_SCHEMA_VERSION:
            raise ValueError(
                f"{path}: schema_version {header.get('schema_version')} non supportata"
            )
        for line in handle:
            if line.strip():
                yield OcrFrame.model_validate_json(line)
