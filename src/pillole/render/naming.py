"""Output file names: `<NN>_<slug>_<lang>.mp4`."""

from __future__ import annotations

import re
import unicodedata

MAX_SLUG = 50
OUTPUT_NAME = re.compile(r"^\d{2,}_[a-z0-9-]*_(it|en)\.mp4$")


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:MAX_SLUG].rstrip("-") or "pillola"


def output_name(pillola: int, title_it: str, lang: str) -> str:
    return f"{pillola:02d}_{slugify(title_it)}_{lang}.mp4"
