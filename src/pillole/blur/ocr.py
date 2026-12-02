"""OCR engines and the `blur/ocr.jsonl` cache (one line per analysed frame)."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from pydantic import BaseModel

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
            from rapidocr import RapidOCR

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
