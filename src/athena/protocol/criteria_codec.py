"""Canonical serialization for typed acceptance criteria.

Criterion authority is boundary-sensitive: durable records preserve the
service-admitted provenance, while HTTP/ACP/model records cannot self-elevate
privileged authorities.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from athena.protocol.tasks import (
    Criterion,
    EvidenceAuthority,
    VerificationIndependence,
    VerificationSpec,
    VerificationType,
)

__all__ = ["decode_criteria", "encode_criteria"]

_UNTRUSTED_AUTHORITIES = frozenset(
    {
        EvidenceAuthority.USER_DECLARED.value,
        EvidenceAuthority.PROJECT_DERIVED.value,
        EvidenceAuthority.OPERATOR_ASSERTION.value,
    }
)


def _items(raw: Any) -> list[Any]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            from athena.protocol.task_codec import TaskCodecError
            raise TaskCodecError("acceptance_criteria must be a JSON array") from exc
    if not isinstance(raw, (list, tuple)):
        from athena.protocol.task_codec import TaskCodecError
        raise TaskCodecError("acceptance_criteria must be a JSON array")
    return list(raw)


def _authority(raw: Any, *, trusted: bool) -> EvidenceAuthority:
    if raw is None:
        return EvidenceAuthority.PROJECT_DERIVED
    try:
        value = EvidenceAuthority(raw)
    except ValueError as exc:
        from athena.protocol.task_codec import TaskCodecError
        raise TaskCodecError(f"invalid EvidenceAuthority: {raw!r}") from exc
    return value if trusted or value.value in _UNTRUSTED_AUTHORITIES else (
        EvidenceAuthority.PROJECT_DERIVED
    )


def encode_criteria(criteria: tuple[Criterion, ...] | None) -> str:
    result = []
    for criterion in criteria or ():
        verification = criterion.verification
        result.append(
            {
                "id": criterion.id,
                "description": criterion.description,
                "required": criterion.required,
                "evidence_required": criterion.evidence_required,
                "evidence_requirement_id": criterion.evidence_requirement_id,
                "verification": (
                    {
                        "type": verification.type.value,
                        "command": verification.command,
                        "path": verification.path,
                        "predicate": verification.predicate,
                        "capability": verification.capability,
                        "evidence_authority": verification.evidence_authority.value,
                        "required_independence": verification.required_independence,
                    }
                    if verification is not None
                    else None
                ),
            }
        )
    return json.dumps(result, sort_keys=True)


def decode_criteria(raw: Any, *, trusted_authority: bool = False) -> tuple[Criterion, ...]:
    """Decode criteria; preserve privileged authority only on durable records."""
    from athena.protocol.task_codec import TaskCodecError

    result: list[Criterion] = []
    for index, item in enumerate(_items(raw)):
        verification: VerificationSpec | None = None
        if isinstance(item, str):
            description = item.strip()
            if not description:
                continue
            verification = (
                VerificationSpec(
                    type=VerificationType.COMMAND,
                    command=description.split(":", 1)[1].strip(),
                )
                if description.casefold().startswith("command:")
                else VerificationSpec(
                    type=VerificationType.MODEL_JUDGMENT,
                    predicate=description,
                )
            )
            result.append(
                Criterion(
                    id=f"ac_{index + 1}",
                    description=description,
                    verification=verification,
                    required=True,
                )
            )
            continue
        if not isinstance(item, Mapping):
            raise TaskCodecError("acceptance criteria entries must be objects")
        verification_data = item.get("verification")
        if verification_data:
            if not isinstance(verification_data, Mapping):
                raise TaskCodecError("criterion verification must be an object")
            verification = VerificationSpec(
                type=VerificationType(verification_data.get("type") or VerificationType.MODEL_JUDGMENT.value),
                command=verification_data.get("command"),
                path=verification_data.get("path"),
                predicate=verification_data.get("predicate"),
                capability=verification_data.get("capability"),
                required_independence=VerificationIndependence(
                    verification_data.get("required_independence")
                    or VerificationIndependence.NONE.value
                ),
                evidence_authority=_authority(
                    verification_data.get("evidence_authority"),
                    trusted=trusted_authority,
                ),
            )
        result.append(
            Criterion(
                id=str(item.get("id") or ""),
                description=str(item.get("description") or ""),
                verification=verification,
                required=bool(item.get("required", True)),
                evidence_required=bool(item.get("evidence_required", False)),
                evidence_requirement_id=(
                    str(item["evidence_requirement_id"])
                    if item.get("evidence_requirement_id") is not None
                    else None
                ),
            )
        )
    return tuple(result)
