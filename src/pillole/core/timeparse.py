"""Parse CLI times: seconds (`842.5`), `mm:ss` or `hh:mm:ss` (fractional seconds allowed)."""

from __future__ import annotations


class TimeFormatError(ValueError):
    pass


def parse_time(value: str) -> float:
    text = value.strip()
    parts = text.split(":")
    if not text or len(parts) > 3:
        raise TimeFormatError(f"tempo non valido: {value!r} (usa secondi, mm:ss o hh:mm:ss)")
    try:
        numbers = [float(p) for p in parts]
    except ValueError as exc:
        raise TimeFormatError(
            f"tempo non valido: {value!r} (usa secondi, mm:ss o hh:mm:ss)"
        ) from exc
    if any(n < 0 for n in numbers) or any(n >= 60 for n in numbers[1:]):
        raise TimeFormatError(f"tempo non valido: {value!r}")
    if any(not p.isdigit() for p in parts[:-1]):
        raise TimeFormatError(f"tempo non valido: {value!r}: solo i secondi possono avere decimali")
    seconds = 0.0
    for n in numbers:
        seconds = seconds * 60 + n
    return seconds


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    total = round(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
