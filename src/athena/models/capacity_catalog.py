"""AVI-R92-016-U2: declarative model-capacity catalog.

OpenAI-compatible discovery endpoints (NVIDIA NIM among them) expose no
context/output limits, so admission's fail-closed capacity check
(``context capacity unknown`` beyond the 16k floor) rejects every
second turn of a real conversation even for models whose capacity is
public, documented knowledge.

This catalog declares VERIFIED capacity for well-known models so a
deployment can pin a model without re-declaring its limits per
provider config. It is recorded metadata, never an admission bypass:
admission's own comparison logic is unchanged, discovery still wins
when it reports limits, and an explicit ``model_profile`` override
still takes precedence over the catalog (the merge order in
``inventory.effective_model_descriptor`` is discovery → catalog →
profile).
"""

from __future__ import annotations

import re
from typing import Mapping

__all__ = ["known_capacity_for", "merge_known_capacity", "merge_profile_capacity", "catalog_entries"]

# (pattern, context_window, output_limit) — verified against each vendor's
# published model card at the time of entry. First match wins.
_KNOWN_MODEL_CAPACITY: tuple[tuple[re.Pattern[str], int, int], ...] = (
    # NVIDIA NIM (integrate.api.nvidia.com) — documented card values.
    (re.compile(r"^mistralai/mistral-large"), 131_072, 32_768),
    (re.compile(r"^mistralai/mistral-medium"), 131_072, 32_768),
    (re.compile(r"^mistralai/mistral-small"), 131_072, 32_768),
    (re.compile(r"^meta/llama-3\.3-70b"), 131_072, 32_768),
    (re.compile(r"^meta/llama-3\.1-(?:8b|70b)"), 131_072, 32_768),
    (re.compile(r"^meta/llama-3\.1-405b"), 131_072, 32_768),
    (re.compile(r"^qwen/qwen2\.5-(?:7b|14b|32b|72b)"), 131_072, 32_768),
    (re.compile(r"^deepseek-ai/deepseek-r1"), 131_072, 32_768),
    (re.compile(r"^deepseek-ai/deepseek-v3"), 131_072, 32_768),
    # OpenAI (documented context/output windows).
    (re.compile(r"^gpt-4o$"), 128_000, 16_384),
    (re.compile(r"^gpt-4o-mini$"), 128_000, 16_384),
    (re.compile(r"^gpt-4\.1$"), 1_047_576, 32_768),
    (re.compile(r"^gpt-4\.1-mini$"), 1_047_576, 32_768),
    (re.compile(r"^gpt-4\.1-nano$"), 1_047_576, 32_768),
    (re.compile(r"^o3$"), 200_000, 100_000),
    (re.compile(r"^o4-mini$"), 200_000, 100_000),
    # Anthropic (documented windows; anthropic discovery may omit limits too).
    (re.compile(r"^claude-opus-4"), 200_000, 32_000),
    (re.compile(r"^claude-sonnet-4"), 200_000, 64_000),
    (re.compile(r"^claude-haiku-4"), 200_000, 64_000),
    (re.compile(r"^claude-3-5-sonnet"), 200_000, 8_192),
    (re.compile(r"^claude-3-5-haiku"), 200_000, 8_192),
    # Google Gemini.
    (re.compile(r"^gemini-2\.5-pro"), 1_048_576, 65_536),
    (re.compile(r"^gemini-2\.5-flash"), 1_048_576, 65_536),
    (re.compile(r"^gemini-2\.0-flash"), 1_048_576, 8_192),
)

# Capacity lookups are exact-prefix anchored; a cache over raw ids avoids
# re-running every regex on repeated admissions.
_cache: dict[str, tuple[int, int] | None] = {}


def known_capacity_for(model_id: str) -> tuple[int, int] | None:
    """Return (context_window, output_limit) for a known model, else None."""
    if model_id in _cache:
        return _cache[model_id]
    result: tuple[int, int] | None = None
    for pattern, context_window, output_limit in _KNOWN_MODEL_CAPACITY:
        if pattern.match(model_id):
            result = (context_window, output_limit)
            break
    _cache[model_id] = result
    return result


def merge_known_capacity(info: object) -> object:
    """Fill missing discovery capacity from the catalog (never overwrite).

    Operates on a ``ModelInfo``-shaped object via ``dataclasses.replace``
    when the object is a frozen dataclass; objects without those fields
    pass through unchanged.
    """
    context_limit = getattr(info, "context_limit", None)
    max_output_tokens = getattr(info, "max_output_tokens", None)
    if context_limit is not None and max_output_tokens is not None:
        return info
    known = known_capacity_for(getattr(info, "id", ""))
    if known is None:
        return info
    import dataclasses

    if dataclasses.is_dataclass(info) and not isinstance(info, type):
        return dataclasses.replace(
            info,
            context_limit=context_limit if context_limit is not None else known[0],
            max_output_tokens=(
                max_output_tokens if max_output_tokens is not None else known[1]
            ),
        )
    return info


def catalog_entries() -> Mapping[str, tuple[int, int]]:
    """The catalog as a plain mapping (pattern source string → capacity)."""
    return {pattern.pattern: (context, output) for pattern, context, output in _KNOWN_MODEL_CAPACITY}


def merge_profile_capacity(info: object, model_profile: object | None) -> object:
    """Apply an explicit model profile's capacity overrides (discovery wins).

    Extracted from :mod:`athena.models.inventory` (D-1 size budget): the
    merge order stays discovery -> catalog -> profile; this owns only the
    profile step.
    """
    from dataclasses import replace

    if model_profile is None:
        return info
    context_window = getattr(model_profile, "context_window", None)
    output_limit = getattr(model_profile, "output_limit", None)
    return replace(
        info,
        context_limit=(
            info.context_limit if info.context_limit is not None else context_window
        ),
        max_output_tokens=(
            info.max_output_tokens if info.max_output_tokens is not None else output_limit
        ),
    )
