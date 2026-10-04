"""Interpreter proposals carry no authority.

Extracted from `AgentKernel.dispatch_interpreter_proposal` into
`athena.kernel.interpreter_dispatch`. The contract pinned here:

* a proposal becomes a canonical capability call and rides the *same* shim the
  primary loop uses — there is no interpreter execution lane;
* provenance is bound from invocation state (`run_state.provider`), not
  dispatcher state, so concurrent tasks cannot overwrite each other's repair
  identity (P0);
* optional dispatch kwargs are probed against the shim's signature rather
  than assumed.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.kernel.interpreter_dispatch import (
    bind_dispatch_kwargs,
    interpreter_call_block,
)


def _proposal(**over):
    base = {
        "capability_id": "fs.read",
        "arguments": {"path": "/tmp/x"},
        "rationale": "observed a read is needed",
    }
    base.update(over)
    return SimpleNamespace(**base)


class _Shim:
    def __init__(self, params):
        import inspect

        def dispatch(task, calls, **kwargs):
            return kwargs

        dispatch.__signature__ = inspect.Signature(
            [
                inspect.Parameter("task", inspect.Parameter.POSITIONAL_OR_KEYWORD),
                inspect.Parameter("calls", inspect.Parameter.POSITIONAL_OR_KEYWORD),
                *[
                    inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, default=None)
                    for n in params
                ],
            ]
        )
        self.dispatch = dispatch


class _Kernel:
    def __init__(self, remaining=42.0):
        self.remaining = remaining
        self.calls: list = []

    def _remaining_runtime_seconds(self, task, state):
        self.calls.append((task, state))
        return self.remaining


class _Context:
    def __init__(self, provider="fake-1"):
        self.run_state = SimpleNamespace(task="task-1", provider=provider)


class TestCallBlock:
    def test_a_proposal_becomes_a_canonical_capability_call(self):
        block = interpreter_call_block(_proposal())
        assert block.capability_id == "fs.read"
        assert block.arguments == {"path": "/tmp/x"}
        assert block.call_id

    def test_missing_arguments_become_an_empty_mapping(self):
        assert interpreter_call_block(_proposal(arguments=None)).arguments == {}


class TestDispatchKwargs:
    def test_runtime_and_provenance_are_bound_when_supported(self):
        kernel, context = _Kernel(), _Context()
        kwargs = bind_dispatch_kwargs(
            kernel, _Shim(["runtime_remaining_s", "provenance"]), context, {}
        )
        assert kwargs["runtime_remaining_s"] == 42.0
        assert kwargs["provenance"].provider_profile_id == "fake-1"
        assert kernel.calls, "runtime seconds must come from invocation state"

    def test_kwargs_are_always_bound_fixed_contract(self):
        """Runtime/provenance kwargs are always bound under the fixed contract."""
        kernel, context = _Kernel(), _Context()
        kwargs = bind_dispatch_kwargs(kernel, _Shim([]), context, {})
        assert kwargs["runtime_remaining_s"] == 42.0
        assert kwargs["provenance"].provider_profile_id == "fake-1"
        assert kernel.calls, "runtime seconds must come from invocation state"

    def test_provenance_comes_from_invocation_not_dispatcher_state(self):
        """Concurrent tasks must not overwrite each other's repair identity."""
        a, b = _Context("provider-a"), _Context("provider-b")
        kernel = _Kernel()
        shim = _Shim(["provenance"])
        assert bind_dispatch_kwargs(kernel, shim, a, {})["provenance"].provider_profile_id == (
            "provider-a"
        )
        assert bind_dispatch_kwargs(kernel, shim, b, {})["provenance"].provider_profile_id == (
            "provider-b"
        )

    def test_existing_kwargs_are_preserved(self):
        kwargs = bind_dispatch_kwargs(_Kernel(), _Shim([]), _Context(), {"existing": 1})
        assert kwargs["existing"] == 1
