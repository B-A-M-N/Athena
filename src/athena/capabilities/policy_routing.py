"""Policy evaluation and reality routing for one prepared capability call.

Split out of :class:`~athena.capabilities.dispatcher.CapabilityDispatcher`
at a real ownership boundary: the dispatcher owns the execution lifecycle;
this module owns what happens *before* an effect may run.

Two orderings are load-bearing and are why this is not a convenience split:

* **effects are resolved before policy is evaluated**, because policy judges
  the effects the executor would actually produce, not the ones the
  descriptor advertises.
* **reality routing happens after policy allows**, never before. A DENY or ASK
  verdict returns without touching the reality gate, and a reality boundary
  denial is returned to the caller as its own terminal result rather than
  being reclassified as an ordinary capability failure.

Returns ``None`` when policy allowed and routing resolved, so the caller may
proceed to cache lookup and invocation.  Any other value is a terminal
result the caller must surface unchanged.
"""

from __future__ import annotations

from typing import Any

from athena.capabilities.dispatch_mechanisms import PolicyGate, _RealityBoundaryDenied
from athena.protocol.policy import PolicyVerdict
from athena.protocol.events import EV

__all__ = ["RouteOutcome", "evaluate_and_route"]


class RouteOutcome:
    """Either a terminal result, or the resolved routing the caller needs.

    The two cases are distinguished explicitly rather than by a ``None``
    sentinel: a terminal result is itself truthy, so returning it directly
    would make ``if routed is None`` the only safe test and an unbound
    unpack would raise at the call site rather than here.
    """

    __slots__ = (
        "combined",
        "effects",
        "isolated_call",
        "reality_metadata",
        "route",
        "routed_workspace",
        "terminal",
    )

    def __init__(
        self, *, combined, effects, routed_workspace, reality_metadata, route, isolated_call
    ):
        self.combined = combined
        self.effects = effects
        self.routed_workspace = routed_workspace
        self.reality_metadata = reality_metadata
        self.route = route
        self.isolated_call = isolated_call
        self.terminal = None

    @classmethod
    def terminal_result(cls, result):
        outcome = cls(
            combined=None,
            effects=(),
            routed_workspace=None,
            reality_metadata={},
            route=None,
            isolated_call=False,
        )
        outcome.terminal = result
        return outcome


async def evaluate_and_route(
    dispatcher: Any,
    *,
    request: Any,
    prepared_call: Any | None,
    workspace: Any,
    executor: Any,
    profile: Any,
    task_policy: Any,
    directives: Any,
    provenance: Any,
):
    receipt = prepared_call.repair_receipt if prepared_call is not None else None
    effects = await dispatcher._resolve_executor_effects(executor, request, workspace)
    evaluated = await dispatcher._evaluate_call_policy(
        request=request,
        workspace=workspace,
        executor=executor,
        effects=effects,
        profile=profile,
        task_policy=task_policy,
        directives=directives,
    )
    combined = evaluated.verdict
    reason = evaluated.reason
    policy_failure = evaluated.failure
    if combined == PolicyVerdict.DENY:
        # DENY and ASK never reach the reality gate.
        denied = await PolicyGate(dispatcher)._deny_path(
            request=request,
            policy_failure=policy_failure,
            reason=reason,
        )
        return RouteOutcome.terminal_result(denied)

    if combined == PolicyVerdict.ASK:
        asked = await PolicyGate(dispatcher)._ask_path(
            request=request,
            workspace=workspace,
            executor=executor,
            effects=effects,
            evaluated=evaluated,
            profile=profile,
            receipt=receipt,
            directives=directives,
            provenance=provenance,
        )
        return RouteOutcome.terminal_result(asked)

    routed_workspace = workspace
    reality_metadata: dict[str, Any] = {}
    route = None
    if policy_failure is not None:
        await dispatcher._emit(
            EV["CAPABILITY_FAILED"],
            {
                "call_id": request.call_id,
                "capability_id": request.capability_id,
                "reason": "verification_effect_ceiling",
                "effects": sorted(effect.value for effect in effects),
            },
            request.task_id,
            causal_id=request.call_id,
        )
        return RouteOutcome.terminal_result(policy_failure)
    try:
        routed_workspace, reality_metadata, route, isolated_call = await PolicyGate(
            dispatcher
        )._route_reality(
            request=request,
            workspace=workspace,
            executor=executor,
            effects=effects,
            directives=directives,
        )
    except _RealityBoundaryDenied as boundary:
        # A reality boundary denial is already the terminal result; it must
        # not be reclassified as an ordinary capability failure.
        return RouteOutcome.terminal_result(boundary.result)
    return RouteOutcome(
        combined=combined,
        effects=effects,
        routed_workspace=routed_workspace,
        reality_metadata=reality_metadata,
        route=route,
        isolated_call=isolated_call,
    )
