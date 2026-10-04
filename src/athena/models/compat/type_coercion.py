"""Unambiguous scalar coercions for repaired tool arguments.

Split out of :func:`~athena.models.compat.toolrepair._repair_pass` at a real
ownership boundary: that function applies the rules in order; this module owns
the coercion rule and, crucially, the line between what it will and will not
guess.

The rule only fires when the target type makes the conversion *unambiguous*:

* a numeric string becomes a number only if it parses, and an integral float
  is narrowed to ``int`` so a schema expecting an integer is not handed a
  float;
* an integer-typed field accepts only a strict optional-sign digit string --
  ``"-?\\d+"`` -- so ``"1.5"`` and ``"0x10"`` are left alone rather than
  coerced to something the model never meant;
* a boolean accepts only exactly ``"true"``/``"false"``, case-insensitively;
* a scalar wrapped into a one-element list only when the schema says array and
  the value is genuinely scalar.

Everything else is left untouched. An ambiguous value is not repaired -- the
model asking something unclear must surface as a validation failure rather
than become a plausible-looking wrong call.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

__all__ = ["coerce_declared_types"]

_INTEGER_TEXT = re.compile(r"-?\d+")


def coerce_declared_types(
    obj: dict[str, Any],
    props: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Apply unambiguous type coercions; return ``(obj, applied_rules)``."""
    rules: list[str] = []
    for prop, spec in props.items():
        if prop not in obj:
            continue
        value = obj[prop]
        expected = spec.get("type")
        if expected == "number" and isinstance(value, str):
            try:
                num = float(value)
            except ValueError:
                continue
            obj[prop] = int(num) if num.is_integer() else num
            rules.append(f"numeric_string:{prop}")
        elif expected == "integer" and isinstance(value, str):
            if _INTEGER_TEXT.fullmatch(value.strip()):
                obj[prop] = int(value)
                rules.append(f"numeric_string:{prop}")
        elif expected == "boolean" and isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "false"):
                obj[prop] = low == "true"
                rules.append(f"bool_string:{prop}")
        elif (
            expected == "array"
            and not isinstance(value, list)
            and isinstance(value, (str, int, float, bool))
        ):
            obj[prop] = [value]
            rules.append(f"scalar_to_array:{prop}")
    return obj, rules
