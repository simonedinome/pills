"""`metadata.json` / `metadata.csv` for WH Learning Lab (SPEC-render)."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from pillole.core.artifacts import Artifact, atomic_write_text

CSV_FIELDS = [
    "webinar_id", "pillola", "lang", "file", "title", "description", "tags", "duration",
    "category", "type", "source_start", "source_end", "blur_enabled",
]  # fmt: skip


class MetadataRow(BaseModel):
    webinar_id: str
    pillola: int
    lang: str
    file: str
    title: str
    description: str
    tags: list[str]
    duration: float
    category: str
    type: str
    source_start: float
    source_end: float
    blur_enabled: bool


class Metadata(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 1

    webinar_id: str
    pillole: list[MetadataRow]


def write_metadata(out_dir: Path, webinar_id: str, rows: list[MetadataRow]) -> None:
    Metadata(webinar_id=webinar_id, pillole=rows).save(out_dir / "metadata.json")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        data = row.model_dump()
        data["tags"] = ";".join(row.tags)
        data["blur_enabled"] = str(row.blur_enabled).lower()
        writer.writerow(data)
    atomic_write_text(out_dir / "metadata.csv", buffer.getvalue())
