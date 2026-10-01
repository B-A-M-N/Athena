"""Resolve explicitly denied capabilities for fabric diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from athena.protocol.capability_inventory import EffectiveCapability

__all__ = ["denied_descriptors"]


def denied_descriptors(
    denied: tuple[str, ...],
    existing: set[str],
    *,
    registry: object,
    list_descriptors: Callable[..., Iterable[Any]],
    task_id: str | None,
    project_id: str | None,
    user_id: str | None,
) -> list[EffectiveCapability]:
    """Resolve explicitly denied capabilities for diagnostics only.

    Duck-types the registry instead of importing its concrete class: this
    removes the only affordances -> capabilities edge, which is what made the
    package cycle the architecture ratchet rejects. Both registries answer
    `resolve`, which is the only contract this loop needs.
    """
    resolve = getattr(registry, "resolve", None)
    out: list[EffectiveCapability] = []
    for capability_id in denied:
        if capability_id in existing:
            continue
        try:
            descriptor = (
                resolve(capability_id)
                if callable(resolve)
                else next(
                    item
                    for item in list_descriptors(
                        task_id=task_id,
                        project_id=project_id,
                        user_id=user_id,
                    )
                    if item.id == capability_id
                )
            )
        except (KeyError, RuntimeError, StopIteration, TypeError, ValueError):
            continue
        out.append(
            EffectiveCapability(
                descriptor=descriptor,
                dependency_ready=False,
                environment_compatible=False,
                policy_reason="policy_denied",
            )
        )
    return out
