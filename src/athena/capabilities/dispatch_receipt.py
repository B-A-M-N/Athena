"""The dispatcher-owned dispatch proof envelope.

Split out of :mod:`athena.capabilities.dispatcher` at a real ownership
boundary, and this one is load-bearing rather than cosmetic.

An executor may attach whatever domain metadata it likes to a result. What it
may **not** do is decide what Athena resolved, executed, mutated, or caused.
Every one of those fields is a proof identity that has to come from an Athena
authority -- the policy engine for resolved effects and resources, the
execution store for the backend actually used, ``MutationRecorder`` for the
mutation ref, the external-effect store for an external receipt, and the
execution id for the causal ref. That is why every argument here is passed in
explicitly rather than read off the result.

The forged-key sweep is the second half of the same guarantee. A loose
``resolved_effects`` or ``mutation_id`` sitting in result metadata would
otherwise survive alongside the envelope and let a consumer read whichever it
preferred. The nested ``dispatch_receipt`` is the only current-schema
authority, so the loose keys are stripped rather than merely ignored.
"""

from __future__ import annotations

from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityResult,
    EffectClass,
)
from athena.protocol.evidence import DispatchReceipt
from athena.protocol.reality import ExecutionDisposition

__all__ = ["attach_dispatch_receipt"]


DISPATCH_RECEIPT_AUTHORITY_KEYS = frozenset(
    {
        "resolved_effects",
        "resolved_resource_ids",
        "execution_backend",
        "reality_disposition",
        "mutation_ref",
        "mutation_id",
        "external_receipt",
        "receipt_id",
        "causal_ref",
        "dispatch_receipt",
    }
)


def attach_dispatch_receipt(

    result: CapabilityResult,

    *,

    request: CapabilityRequest,

    effects: tuple[EffectClass, ...] | frozenset[EffectClass],

    resource_ids: tuple[str, ...],

    execution_backend: str | None,

    reality_disposition: ExecutionDisposition | None,

    mutation_ref: str | None = None,

    external_receipt: str | None = None,

    causal_ref: str | None = None,

) -> CapabilityResult:

    """Finalize one result with the dispatcher-owned proof envelope.



    Executors may attach useful domain metadata, but they cannot define what

    Athena resolved, executed, mutated, or caused.  Mutation, external, and

    causal proof identities must be passed in explicitly from Athena

    authorities (MutationRecorder / ExecutionStore / ExternalEffectStore);

    arbitrary result metadata is never trusted into the receipt.

    """

    metadata = dict(result.metadata or {})

    receipt = DispatchReceipt(

        call_id=request.call_id,

        capability_id=request.capability_id,

        resolved_effects=tuple(effect.value for effect in effects),

        resolved_resource_ids=tuple(str(item) for item in resource_ids if str(item)),

        execution_backend=str(execution_backend) if execution_backend else None,

        reality_disposition=(

            reality_disposition.value if reality_disposition is not None else None

        ),

        mutation_ref=mutation_ref,

        causal_ref=causal_ref,

        external_receipt=external_receipt,

    )

    # Do not let a forged loose key remain in the result projection.  The

    # nested envelope is the only current-schema authority.

    for key in DISPATCH_RECEIPT_AUTHORITY_KEYS:

        metadata.pop(key, None)

    metadata["dispatch_receipt"] = receipt.to_record()

    object.__setattr__(result, "metadata", metadata)

    return result
