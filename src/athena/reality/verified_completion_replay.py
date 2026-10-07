"""Typed identity helpers for replaying one prepared Reality proof."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.shadow.persistence import manifest_fingerprint

__all__ = ["replay_verified_completion"]


def replay_verified_completion(manifest: Mapping[str, Any]) -> str:
    """Return the revision identity represented by a prepared proof manifest."""
    return manifest_fingerprint(dict(manifest))
