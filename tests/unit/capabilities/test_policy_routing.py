"""Policy evaluation and reality routing happen in a fixed order.

Split from `CapabilityDispatcher._dispatch_prepared_core` into
`athena.capabilities.policy_routing`.  Two things are pinned:

* **effects are resolved before policy is evaluated**, so policy judges what
  the executor would actually do rather than what its descriptor advertises;
* **reality routing happens only after policy allows** -- a DENY or ASK
  verdict returns a terminal outcome and never touches the reality gate.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.capabilities.policy_routing import RouteOutcome
from athena.protocol.policy import PolicyVerdict


class TestRouteOutcome:
    def test_a_routing_outcome_carries_no_terminal_result(self):
        outcome = RouteOutcome(
            combined=PolicyVerdict.ALLOW,
            effects=("read_local",),
            routed_workspace="ws",
            reality_metadata={},
            route="local",
            isolated_call=False,
        )
        assert outcome.terminal is None

    def test_a_terminal_outcome_is_distinguishable_from_a_routing_one(self):
        """A terminal result is itself truthy, so the cases must be explicit.

        Using ``None`` as the sentinel made a returned CapabilityResult get
        unpacked as if it were routing state.
        """
        result = object()
        outcome = RouteOutcome.terminal_result(result)
        assert outcome.terminal is result

    def test_routing_fields_are_unset_on_a_terminal_outcome(self):
        outcome = RouteOutcome.terminal_result(object())
        assert outcome.routed_workspace is None
        assert outcome.combined is None


class _Dispatcher:
    """Records the order in which the phases were exercised."""

    def __init__(self, *, verdict, failure=None):
        self.calls: list[str] = []
        self._verdict = verdict
        self._failure = failure

    async def _resolve_executor_effects(self, executor, request, workspace):
        self.calls.append("resolve_effects")
        return ("read_local",)

    async def _evaluate_call_policy(self, **kwargs):
        self.calls.append("evaluate_policy")
        return SimpleNamespace(verdict=self._verdict, reason="r", failure=self._failure)

    async def _emit(self, *a, **k):
        return None


async def _run(dispatcher):
    from athena.capabilities.policy_routing import evaluate_and_route

    return await evaluate_and_route(
        dispatcher,
        request=SimpleNamespace(call_id="c1", task_id=None, capability_id="fs.read"),
        prepared_call=None,
        workspace=SimpleNamespace(),
        executor=SimpleNamespace(),
        profile=None,
        task_policy=None,
        directives=None,
        provenance=None,
    )


class TestOrdering:
    async def test_effects_are_resolved_before_policy_is_evaluated(self):
        dispatcher = _Dispatcher(verdict=PolicyVerdict.DENY)
        await _run(dispatcher)
        assert dispatcher.calls.index("resolve_effects") < dispatcher.calls.index("evaluate_policy")

    @pytest.mark.parametrize("verdict", [PolicyVerdict.DENY, PolicyVerdict.ASK])
    async def test_a_non_allow_verdict_yields_a_terminal_outcome(self, verdict, monkeypatch):
        """DENY and ASK must not reach reality routing."""
        import athena.capabilities.policy_routing as routing

        class _Gate:
            def __init__(self, *a, **k):
                pass

            async def _deny_path(self, **k):
                return "DENIED"

            async def _ask_path(self, **k):
                return "ASKED"

            async def _route_reality(self, **k):
                raise AssertionError("reality routing must not run before policy allows")

        monkeypatch.setattr(routing, "PolicyGate", _Gate)
        dispatcher = _Dispatcher(verdict=verdict)
        outcome = await _run(dispatcher)
        assert outcome.terminal in {"DENIED", "ASKED"}
