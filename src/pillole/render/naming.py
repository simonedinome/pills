"""Output file names: `<NN>_<slug>_<lang>.mp4`."""

from __future__ import annotations

import re
import unicodedata

MAX_SLUG = 50
# short Italian/English function words that read badly at the end of a shortened name
_DANGLING = frozenset(
    {
        "e", "ed", "o", "di", "da", "a", "al", "la", "il", "lo", "le", "i", "gli", "un", "una",
        "del", "della", "dei", "delle", "con", "per", "su", "sul", "sulla", "nel", "nella",
        "tra", "fra", "the", "and", "of", "to", "for", "with", "in", "on", "an",
    }
)  # fmt: skip
OUTPUT_NAME = re.compile(r"^\d{2,}_[a-z0-9-]*_(it|en)\.mp4$")


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if len(slug) > MAX_SLUG:
        cut = slug[: MAX_SLUG + 1]
        slug = cut[: cut.rfind("-")] if "-" in cut else slug[:MAX_SLUG]  # whole words only
        words = slug.split("-")
        while len(words) > 1 and words[-1] in _DANGLING:
            words.pop()
        slug = "-".join(words)
    return slug.strip("-") or "pillola"


def output_name(pillola: int, title_it: str, lang: str) -> str:
    return f"{pillola:02d}_{slugify(title_it)}_{lang}.mp4"
