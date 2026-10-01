"""Canonical external-effect identity derivation."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

__all__ = ['canonical_http_identity', 'canonical_identity_value']

def canonical_http_identity(arguments: Mapping[str, Any]) -> str:
    method = str(arguments.get("method") or "GET").upper()
    parsed = urlsplit(str(arguments.get("url") or ""))
    hostname = (parsed.hostname or "").casefold().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        port = None
    default_port = (parsed.scheme.casefold() == "http" and port == 80) or (
        parsed.scheme.casefold() == "https" and port == 443
    )
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    netloc = hostname
    if port is not None and not default_port:
        netloc = f"{netloc}:{port}"
    normalized_url = urlunsplit(
        (
            parsed.scheme.casefold(),
            netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )
    return f"{method} {normalized_url}"


def canonical_identity_value(field: str, value: Any) -> Any:
    if field.endswith("path") or field == "path":
        return os.path.realpath(str(value or ""))
    if isinstance(value, str):
        return value.strip()
    return value


