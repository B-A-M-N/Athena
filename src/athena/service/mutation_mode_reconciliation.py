"""Reconciling the legacy and typed mutation-mode inputs at intake.

Split out of :mod:`athena.service.task_intake` at a real ownership boundary:
intake owns building the ``TaskSpec``; this module owns the one place where
the deprecated ``mutation_mode`` metadata key and the typed
``mutation_mode`` field are reconciled.

The rule is that a conflict is always an error, never a silent preference. A
caller that sends both, and disagrees with itself, has made a mistake about
what isolation it asked for -- and quietly choosing the typed field would hide
that mistake and could grant less isolation than the legacy value promised.
Unparseable legacy values are rejected for the same reason: a typo in a
deprecated key must not quietly downgrade to no isolation.

When only one source is present it is used as-is; when neither is present the
caller's typed value stays ``None`` so the defaulting layers downstream can
still apply.
"""

from __future__ import annotations

from athena.protocol.tasks import MutationMode

__all__ = ["resolve_mutation_mode"]


def resolve_mutation_mode(
    typed: MutationMode | None,
    legacy_raw: object,
) -> MutationMode | None:
    """Return the one agreed mutation mode, refusing any conflict."""
    if typed is not None and legacy_raw is not None:
        try:
            legacy_value = MutationMode(str(legacy_raw))
        except ValueError as exc:
            raise ValueError("legacy mutation_mode conflicts with typed mutation_mode") from exc
        if legacy_value is not typed:
            raise ValueError("typed mutation_mode conflicts with legacy metadata mutation_mode")
    return typed if typed is not None else legacy_raw
