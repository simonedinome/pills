"""Shared HTTP call with retry and error classification for REST providers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from pillole.core.retry import ProviderError, TransientError, retry


def post_file(
    url: str,
    *,
    step: str,
    provider: str,
    headers: dict[str, str],
    file_field: str,
    path: Path,
    mime: str,
    data: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    """POST `path` as multipart and return the JSON body, retrying transient failures."""

    def call() -> dict[str, Any]:
        try:
            with path.open("rb") as handle:
                response = httpx.post(
                    url,
                    headers=headers,
                    files={file_field: (path.name, handle, mime)},
                    data=data,
                    timeout=timeout,
                )
        except httpx.TimeoutException as exc:
            raise TransientError(f"{provider}: timeout") from exc
        except httpx.TransportError as exc:
            raise TransientError(f"{provider}: errore di rete ({type(exc).__name__})") from exc
        return _json_or_raise(response, provider)

    return retry(call, step=step)


def _json_or_raise(response: httpx.Response, provider: str) -> dict[str, Any]:
    code = response.status_code
    if code == 429 or code >= 500:
        raise TransientError(f"{provider}: HTTP {code}")
    if code in (401, 403):
        raise ProviderError(f"{provider}: chiave API non valida o senza permessi (HTTP {code}).")
    if code >= 400:
        raise ProviderError(f"{provider}: richiesta rifiutata (HTTP {code}): {response.text[:300]}")
    try:
        body: dict[str, Any] = response.json()
    except ValueError as exc:
        raise ProviderError(f"{provider}: risposta non JSON (HTTP {code}).") from exc
    return body
