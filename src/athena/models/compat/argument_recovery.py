"""Recovering a usable argument object from malformed model output.

Split out of :func:`~athena.models.compat.toolrepair._repair_pass` at a real
ownership boundary: that function applies the *ordered* rules; this module owns
the first three -- the ones that turn a string the model sent back into the
object the schema expects.

The three rules are ordered deliberately, and the order is load-bearing:

1. ``json_double_decode`` -- the model JSON-encoded a string that was itself
   already JSON. Unwrapping once recovers the object.
2. ``control_char_escape`` -- raw newlines/tabs inside JSON strings make the
   payload lexically invalid. Escaping them is a *lexical* repair: the value
   never parsed at all, so this is proven safe rather than guessed.
3. ``json_string_parse`` -- the model sent the object as a bare JSON string
   without double encoding.

Rule 2 only runs when rule 1 did not fire, and each rule records itself in
``ctx.rules`` so a repair receipt names exactly what was changed. None of these
rules invent or drop fields; they only recover the envelope.
"""

from __future__ import annotations

import json
import re
from typing import Any

__all__ = ["recover_argument_object"]

#: A raw control character appearing inside a JSON string literal.
_CONTROL_IN_STRING = re.compile(r"[\n\r\t]")


def recover_argument_object(
    args: Any,
    *,
    escape_controls: Any,
) -> tuple[Any, bool, list[str]]:
    """Return ``(object, changed, applied_rules)`` after the recovery rules."""
    rules: list[str] = []
    obj = args

    # Rule 1a: double-encoded JSON string.
    if isinstance(obj, str):
        stripped = obj.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                obj = parsed
                rules.append("json_double_decode")

    # Rule 1b: raw control characters inside JSON strings (lexical proof).
    if isinstance(obj, str) and not rules and '"' in obj and _CONTROL_IN_STRING.search(obj):
        fixed = escape_controls(obj)
        if fixed != obj:
            try:
                parsed = json.loads(fixed)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                obj = parsed
                rules.append("control_char_escape")

    # Rule 1c: direct parse of non-dict (e.g. model sent a JSON array wrapper).
    if isinstance(obj, str):
        try:
            parsed = json.loads(obj)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            obj = parsed
            rules.append("json_string_parse")

    return obj, bool(rules), rules
