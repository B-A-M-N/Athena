"""Routing an interpreter proposal through the canonical dispatch path.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the interpreter extension observes and proposes; this module owns
getting that proposal onto the one dispatch path.

The contract is that **a proposal carries no authority.** It is converted to
a `CapabilityCallBlock` and rides the same shim the primary loop uses —
repair -> policy -> approval -> execution -> durable evidence. There is
deliberately no special-cased interpreter execution lane, because a second
lane would be a second authority.

Provenance is bound from *invocation* state (`run_state.provider`, set by the
subturn that produced the proposal) rather than dispatcher state, so
concurrent tasks cannot overwrite each other's repair identity (P0).
"""

from __future__ import annotations

from typing import Any

from athena.protocol.messages import CapabilityCallBlock
from athena.protocol.ids import new_id

__all__ = ["bind_dispatch_kwargs", "interpreter_call_block"]


def interpreter_call_block(proposal: Any) -> CapabilityCallBlock:
    """Convert a proposal into the canonical capability call shape."""
    return CapabilityCallBlock(
        call_id=new_id("call"),
        capability_id=proposal.capability_id,
        arguments=dict(proposal.arguments or {}),
    )


def bind_dispatch_kwargs(
    kernel: Any,
    shim: Any,
    context: Any,
    dispatch_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Add runtime/provenance kwargs to the fixed KernelDispatchPort contract."""
    dispatch_kwargs["runtime_remaining_s"] = kernel._remaining_runtime_seconds(
        context.run_state.task, context.run_state
    )
    from athena.protocol.capabilities import DispatchProvenance

    dispatch_kwargs["provenance"] = DispatchProvenance(
        provider_profile_id=context.run_state.provider,
        model_id=None,
        repair_mode=None,
    )
    return dispatch_kwargs
