"""Interception of model-issued clarification requests before dispatch.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: a clarification request is *kernel-owned*, not a capability
execution, so it is intercepted before the dispatcher ever sees the turn.

The invariant is precise and is why this is not simply "if request_input,
handle it":

* **every model-issued tool call must receive exactly one result.** When a
  clarification co-occurs with other calls, those calls are *not* executed
  and each gets a deterministic "suspended for operator clarification"
  result. Silently dropping the other call IDs would leave the transcript
  with unanswered calls, which is how a run deadlocks on its own history.

The interception happens before dispatch so the task can park in
WAITING_INPUT even when the turn compiled no other tools.
"""

from __future__ import annotations

from typing import Any

from athena.protocol.messages import CapabilityResultBlock

__all__ = ["CLARIFICATION_CAPABILITY_ID", "SUSPENDED_FOR_CLARIFICATION", "intercept_clarification"]

#: The capability id the model uses to ask the operator a question.
CLARIFICATION_CAPABILITY_ID = "request_input"

#: The deterministic result handed to calls displaced by a clarification.
SUSPENDED_FOR_CLARIFICATION = "not executed: turn suspended for operator clarification"


async def intercept_clarification(
    kernel: Any,
    task: Any,
    state: Any,
    response: Any,
    calls: list[Any],
) -> Any | None:
    """Handle a clarification turn, or return ``None`` to proceed to dispatch.

    ``None`` means this turn carries no clarification request and the normal
    dispatch path owns it.
    """
    input_calls = [c for c in calls if c.capability_id == CLARIFICATION_CAPABILITY_ID]
    if not input_calls:
        return None
    # Every model-issued tool call must receive exactly one result.  When a
    # clarification co-occurs with other calls the clarification wins the turn:
    # the others are not executed and each gets a deterministic result, which
    # prevents silently dropping call IDs.
    other_calls = [c for c in calls if c not in input_calls]
    if other_calls:
        suspended = [
            CapabilityResultBlock(
                call_id=c.call_id,
                capability_id=c.capability_id,
                ok=False,
                error=SUSPENDED_FOR_CLARIFICATION,
            )
            for c in other_calls
        ]
        await kernel._append_results(task, suspended, calls=other_calls)
    return await kernel._input_request_path(task, state, response, input_calls)
