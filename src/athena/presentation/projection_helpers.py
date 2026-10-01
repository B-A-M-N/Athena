"""Pure preview and JSON-safety helpers for the canonical projection."""

from __future__ import annotations

import base64
import binascii
import difflib
from collections.abc import Mapping
from typing import Any

from athena.presentation.code_view import MAX_CODE_PREVIEW, bounded_preview
from athena.presentation.text import sanitize_terminal_text

__all__ = [
    "_content_from_args",
    "_content_preview",
    "_diff_preview",
    "_json_safe",
    "_progress_label",
]


def _content_preview(value: object) -> tuple[str, bool]:
    if value is None:
        return "", False
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return "", False
    text = str(value)
    if len(text) > MAX_CODE_PREVIEW * 2:
        text = text[: MAX_CODE_PREVIEW * 2]
    return bounded_preview(text)


def _content_from_args(args: Mapping[str, Any]) -> tuple[str, bool]:
    for key in ("content", "new_content"):
        if args.get(key) is not None:
            return _content_preview(args[key])
    for key in ("content_base64", "new_content_base64"):
        value = args.get(key)
        if value is None:
            continue
        try:
            raw = base64.b64decode(str(value)[: MAX_CODE_PREVIEW * 2], validate=True)
            return bounded_preview(raw.decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return "", False
    return "", False


def _diff_preview(payload: Mapping[str, Any], args: Mapping[str, Any]) -> tuple[str, ...]:
    supplied = payload.get("diff") or payload.get("diff_preview") or args.get("diff")
    if isinstance(supplied, str):
        text, _ = bounded_preview(supplied)
        return tuple(text.splitlines())
    if isinstance(supplied, (list, tuple)):
        lines: list[str] = []
        for item in supplied:
            line, truncated = bounded_preview(item, limit=4096)
            lines.extend(line.splitlines() or [""])
            if truncated:
                break
        return tuple(lines[:256])
    before = args.get("before_content") or args.get("old_content")
    after = args.get("new_content") or args.get("content")
    if before is None or after is None:
        return ()
    before_text, _ = bounded_preview(before)
    after_text, _ = bounded_preview(after)
    return tuple(
        difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
        )
    )[:256]


def _progress_label(payload: Mapping[str, Any]) -> tuple[str, float | None, bool]:
    # CapabilityDispatcher's canonical determinate-progress contract calls
    # the numerator ``value``.  ``current`` is retained as a compatibility
    # alias for older producers and external event replays.
    current = payload.get("value", payload.get("current"))
    total = payload.get("total")
    determinate = bool(payload.get("determinate"))
    if isinstance(current, (int, float)) and isinstance(total, (int, float)) and total > 0:
        return f"{current:g}/{total:g}", float(current) / float(total), True
    message = payload.get("message") or payload.get("progress") or "active"
    return sanitize_terminal_text(message), None, determinate


def _json_safe(value: Any, *, depth: int = 0) -> Any:
    if depth > 5:
        return sanitize_terminal_text(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {
            str(key): _json_safe(item, depth=depth + 1) for key, item in list(value.items())[:64]
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, depth=depth + 1) for item in list(value)[:64]]
    return sanitize_terminal_text(value)
