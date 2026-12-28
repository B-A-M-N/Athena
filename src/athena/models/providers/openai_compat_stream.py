"""SSE streaming translation for OpenAI-compatible providers (D-1 extraction).

Moved verbatim from :mod:`athena.models.providers.openai_compat`: the provider
owns request construction and non-streaming completion; this module owns the
``data:``-frame loop, tool-call accumulation, and final response assembly.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from athena.models.providers.openai_compat import (
    _capability_id_from_wire,
    _emit_candidate,
    _reported_cost_usd,
    _response_metadata,
)
from athena.protocol.messages import CapabilityCallBlock, ContentBlock, ReasoningBlock, TextBlock
from athena.protocol.models import (
    ModelDelta,
    ModelEvent,
    ModelEventType,
    ModelRequest,
    ModelResponse,
    UsageInfo,
)


async def stream_events(
    provider: Any, request: ModelRequest, resp: httpx.Response
) -> AsyncIterator[ModelEvent]:
    tool_calls: dict[int, dict[str, str]] = {}
    usage = UsageInfo()
    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    stream_complete = False
    async for line in resp.aiter_lines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            stream_complete = True
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        usage_raw = chunk.get("usage")
        if usage_raw:
            details = usage_raw.get("prompt_tokens_details") or {}
            cached = int(details.get("cached_tokens") or 0)
            prompt = int(usage_raw.get("prompt_tokens") or 0)
            usage = UsageInfo(
                input_tokens=prompt,
                output_tokens=int(usage_raw.get("completion_tokens") or 0),
                reasoning_tokens=int(usage_raw.get("reasoning_tokens") or 0),
                cost_usd=_reported_cost_usd(usage_raw),
                cache_read_tokens=cached,
                uncached_input_tokens=max(prompt - cached, 0),
                provider_metadata={"raw_usage": usage_raw},
            )
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}
        if delta.get("reasoning_content"):
            reasoning_parts.append(delta["reasoning_content"])
            yield ModelEvent(
                type=ModelEventType.REASONING,
                request_id=request.request_id,
                delta=ModelDelta(
                    request_id=request.request_id,
                    reasoning=delta["reasoning_content"],
                ),
            )
        if delta.get("content"):
            text_parts.append(delta["content"])
            yield ModelEvent(
                type=ModelEventType.DELTA,
                request_id=request.request_id,
                delta=ModelDelta(request_id=request.request_id, text=delta["content"]),
            )
        for tc in delta.get("tool_calls") or []:
            accumulate_tool_call(tc, tool_calls)
    for call in tool_calls.values():
        candidate = _emit_candidate(
            call["call_id"],
            call["name"],
            call["arguments"],
            completion_state="CLEAN" if stream_complete else "INTERRUPTED",
            provider_profile_id=request.metadata.get("provider_profile_id"),
            model_id=request.model,
            stream="openai-compat",
        )
        yield ModelEvent(
            type=ModelEventType.DELTA,
            request_id=request.request_id,
            delta=ModelDelta(
                request_id=request.request_id,
                text="",
                block=CapabilityCallBlock(
                    type="capability_call",
                    call_id=call["call_id"],
                    capability_id=_capability_id_from_wire(call["name"]),
                    arguments=candidate.parsed_arguments or {},
                    candidate=candidate,
                ),
            ),
        )
    blocks: list[ContentBlock] = []
    if reasoning_parts:
        blocks.append(ReasoningBlock(type="reasoning", text="".join(reasoning_parts)))
    if text_parts:
        blocks.append(TextBlock(type="text", text="".join(text_parts)))
    yield ModelEvent(
        type=ModelEventType.DONE,
        request_id=request.request_id,
        response=ModelResponse(
            request_id=request.request_id,
            model=request.model,
            provider=request.provider,
            blocks=tuple(blocks),
            finish_reason="stop",
            usage=usage,
            metadata=_response_metadata(request),
        ),
    )



def accumulate_tool_call(tc: dict[str, Any], tool_calls: dict[int, dict[str, str]]) -> None:
    index = tc.get("index", 0)
    fn = tc.get("function") or {}
    slot = tool_calls.setdefault(index, {"call_id": "", "name": "", "arguments": ""})
    if tc.get("id"):
        slot["call_id"] = tc["id"]
    if fn.get("name"):
        slot["name"] = fn["name"]
    if fn.get("arguments"):
        slot["arguments"] += fn["arguments"]
