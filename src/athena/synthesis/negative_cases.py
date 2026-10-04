"""Deterministic contract-negative inputs derived from JSON Schema.

Split out of :mod:`athena.synthesis.helpers` at a real ownership boundary:
helpers owns candidate admission and proof assembly; this module owns
generating the negative half of a contract's test set.

These are **service-owned** cases, not model-authored examples, and that
distinction is the point. A generated capability is admitted on the strength
of the same validator the dispatcher will use, so the negative cases have to be
derived from the declared schema rather than whatever the model felt like
writing. Deriving them means every object contract gets at least one
root-type violation, and constrained properties add required/type/bounds
cases on top.

Nothing here executes generated code. Producing a malformed input is not the
same as observing that it was rejected -- that comparison happens at the
admission boundary.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from athena.schema import validate_schema

__all__ = ["service_negative_cases"]


def service_negative_cases(schema: Mapping[str, object]) -> list[dict[str, object]]:
    """Generate deterministic contract-negative inputs from JSON Schema.

    These are service-owned checks, not model-authored examples.  They never
    execute generated code: the admission boundary must prove that malformed
    input is rejected by the same validator used by the dispatcher.  The
    root-type mutation gives every object contract at least one negative case;
    constrained properties add representative required/type/bounds cases.
    """
    schema_type = schema.get("type")
    invalid_root: object | None = None
    if schema_type == "object":
        invalid_root = []
    elif schema_type == "array":
        invalid_root = {}
    elif schema_type == "string":
        invalid_root = 1
    elif schema_type in {"integer", "number"}:
        invalid_root = "not-a-number"
    elif schema_type == "boolean":
        invalid_root = "not-a-boolean"
    elif schema_type == "null":
        invalid_root = {}

    candidates: list[dict[str, object]] = []
    if invalid_root is not None:
        candidates.append(
            {
                "input": invalid_root,
                "source": "service_negative",
                "expect_invalid_input": True,
            }
        )
    if schema_type != "object":
        return candidates

    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        properties = {}
    required = schema.get("required")
    if isinstance(required, Sequence) and not isinstance(required, (str, bytes)):
        required_names = [str(name) for name in required]
        if required_names:
            candidates.append(
                {
                    "input": {},
                    "source": "service_negative",
                    "expect_invalid_input": True,
                    "mutator": "remove_required",
                    "field": required_names[0],
                }
            )
    if schema.get("additionalProperties") is False:
        candidates.append(
            {
                "input": {"__athena_unknown_field__": True},
                "source": "service_negative",
                "expect_invalid_input": True,
                "mutator": "add_unknown_property",
            }
        )

    for raw_name, raw_spec in properties.items():
        name = str(raw_name)
        if not isinstance(raw_spec, Mapping):
            continue
        value: object | None = None
        has_value = True
        value_type = raw_spec.get("type")
        if value_type == "string":
            value = 1
            if isinstance(raw_spec.get("minLength"), int) and raw_spec["minLength"] > 0:
                value = ""
        elif value_type in {"integer", "number"}:
            value = "not-a-number"
        elif value_type == "boolean":
            value = "not-a-boolean"
        elif value_type == "array":
            value = {}
        elif value_type == "object":
            value = []
        elif value_type == "null":
            value = True
        elif isinstance(raw_spec.get("enum"), Sequence) and raw_spec["enum"]:
            value = "__athena_invalid_enum__"
        else:
            has_value = False
        if has_value:
            candidates.append(
                {
                    "input": {name: value},
                    "source": "service_negative",
                    "expect_invalid_input": True,
                    "mutator": "wrong_type_or_enum",
                    "field": name,
                }
            )

    # Schemas expressed through composition (oneOf/anyOf/not/const, or a
    # schema without an explicit root type) may not expose a property-level
    # mutation. Probe a small fixed corpus and retain the first value that the
    # same validator rejects. This keeps negative proof service-owned without
    # inventing a case that is actually valid for the contract.
    probe_values: tuple[object, ...] = (None, [], {}, "", 0, False)
    for value in probe_values:
        if validate_schema(dict(schema), value):
            candidates.append(
                {
                    "input": value,
                    "source": "service_negative",
                    "expect_invalid_input": True,
                    "mutator": "schema_constraint",
                }
            )
            break

    unique: list[dict[str, object]] = []
    seen: set[str] = set()
    for case in candidates:
        identity = json.dumps(case, sort_keys=True, separators=(",", ":"), default=str)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(case)
    return unique
