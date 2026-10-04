"""Construction of a generated capability record.

Split out of :class:`~athena.synthesis.engine.SynthesisEngine` at a real
ownership boundary: the engine owns candidate lifecycle; this module builds
the untrusted record that lifecycle then validates.

The invariant is that **construction grants nothing**.  A freshly built
candidate carries a fixed, minimal effective-effect authority regardless of
what the caller asked for, and no validation state at all.  It becomes
callable only through the separate validation path, so a request cannot
smuggle write or network authority in by naming it at creation time.

When no explicit id is supplied, the identity is *derived* from canonical
content, so the same generated capability is stable across a retry rather
than acquiring a second mutable identity.
"""

from __future__ import annotations

import hashlib

from athena.protocol.capabilities import EffectClass
from athena.synthesis.helpers import (
    _GENERATED_EFFECTIVE_AUTHORITY as GENERATED_EFFECTIVE_AUTHORITY,
    canonical_generated_identity,
)
from athena.synthesis.models import SyntheticCapability

__all__ = ["GENERATED_EFFECTIVE_AUTHORITY", "build_generated_capability"]

#: Bounded representative-input sample retained per candidate.
_MAX_REPRESENTATIVE_INPUTS = 32

#: Runtimes a generated capability may declare.
SUPPORTED_RUNTIMES = frozenset({"python", "python_persistent"})


def build_generated_capability(
    *,
    capability_id: str | None = None,
    name: str,
    description: str,
    code: str,
    runtime: str = "python",
    input_schema: dict | None = None,
    output_schema: dict | None = None,
    effects: set | frozenset | None = None,
    task_id: str | None = None,
    provenance: dict | None = None,
    validation_cases: list[dict] | None = None,
    required_dependencies: tuple = (),
    required_capabilities: tuple[str, ...] = (),
    evidence_dependencies: tuple = (),
    family_id: str | None = None,
    revision: int = 1,
    parent_revision: int | None = None,
    active_revision: int | None = None,
    supersedes: tuple[str, ...] = (),
    superseded_by: str | None = None,
    representative_inputs: list[dict] | None = None,
    predecessor_snapshot: dict | None = None,
) -> SyntheticCapability:
    """Create (but do not yet trust) a synthetic capability.

    ``validation_cases`` are ``[{"args": {...}, "expect_output_contains": ...}]``
    executed in a subprocess sandbox before the capability becomes callable.
    """
    if runtime not in SUPPORTED_RUNTIMES:
        raise ValueError(f"unsupported generated runtime: {runtime}")
    cap = SyntheticCapability(
        id=capability_id or f"synth_{name}",
        name=name,
        description=description,
        code=code,
        input_schema=(
            input_schema if input_schema is not None else {"type": "object", "properties": {}}
        ),
        output_schema=output_schema,
        effects=frozenset(effects or {EffectClass.READ_LOCAL}),
        task_id=task_id,
        provenance=provenance or {},
        validation={},
        runtime=runtime,
        validation_cases=[dict(case) for case in validation_cases or []],
        required_dependencies=required_dependencies,
        required_capabilities=tuple(sorted(set(required_capabilities))),
        evidence_dependencies=tuple(evidence_dependencies),
        family_id=family_id or str((provenance or {}).get("family_id") or f"generated:{name}"),
        revision=revision,
        parent_revision=parent_revision,
        active_revision=active_revision,
        supersedes=tuple(str(item) for item in supersedes),
        superseded_by=superseded_by,
        effective_effects=GENERATED_EFFECTIVE_AUTHORITY,
        id_generated=capability_id is None,
        representative_inputs=[
            dict(item) for item in (representative_inputs or [])[:_MAX_REPRESENTATIVE_INPUTS]
        ],
        predecessor_snapshot=(
            dict(predecessor_snapshot) if predecessor_snapshot is not None else None
        ),
    )
    if capability_id is None:
        cap.id = (
            "synth_" + hashlib.sha256(canonical_generated_identity(cap).encode()).hexdigest()[:20]
        )
    return cap
