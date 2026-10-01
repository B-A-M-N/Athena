"""Neutral model-response summary projection."""

from __future__ import annotations

from athena.protocol.messages import TextBlock
from athena.protocol.models import ModelResponse

__all__ = ["response_summary"]


def response_summary(response: ModelResponse) -> str:
    parts = [b.text for b in response.blocks if isinstance(b, TextBlock) and b.text]
    return "\n".join(parts)
