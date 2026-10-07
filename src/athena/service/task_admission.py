"""Canonical transforming task-admission port."""

from __future__ import annotations

from typing import Any

from athena.protocol.errors import ServiceNotReady


__all__ = ["admit_task_spec"]


async def admit_task_spec(service: Any, spec: Any, *, trusted: bool = False) -> Any:
    """Normalize, readiness-check, and metadata-validate a pre-built task."""
    ports = getattr(service, "_task_intake", None)  # architecture-lint: allow domain-host-attribute-reachthrough
    if ports is not None and hasattr(ports, "_ports"):
        try:
            await ports._ports.committed_effects(spec.id)
        except (AttributeError, TypeError, ValueError):
            pass
    normalized = service.normalize_spec(spec, trusted=trusted)
    await service.require_task_ready(normalized)
    if not trusted:
        metadata = dict(normalized.metadata or {})
        intake_owner = str(metadata.get("_intake_owner") or "")
        for key in metadata:
            if str(key).startswith("_") and str(key) not in {"_athena_trusted"} and intake_owner != "athena":
                raise ValueError(f"reserved Athena metadata: {key}")
    readiness = await service.check_complex_coding_readiness(normalized)
    if not readiness.get("ready", False):
        raise ServiceNotReady(
            "complex coding requires candidate isolation and independent verification runtime",
            missing=[gap["check"] for gap in readiness.get("required_gaps", ())],
            gaps=readiness.get("required_gaps", ()),
        )
    return normalized
