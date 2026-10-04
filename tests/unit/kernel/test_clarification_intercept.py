"""Clarification requests are kernel-owned, intercepted before dispatch.

Extracted from `AgentKernel._dispatch` into
`athena.kernel.clarification_intercept`. The invariant pinned here is the
precise one: **every model-issued tool call must receive exactly one result.**

When a clarification co-occurs with other calls, those calls are not executed
and each gets a deterministic "suspended" result. Silently dropping the other
call IDs would leave the transcript with unanswered calls.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.kernel.clarification_intercept import (
    CLARIFICATION_CAPABILITY_ID,
    SUSPENDED_FOR_CLARIFICATION,
    intercept_clarification,
)


def _call(call_id, capability_id="fs.read"):
    return SimpleNamespace(call_id=call_id, capability_id=capability_id)


class _Kernel:
    def __init__(self):
        self.appended: list = []
        self.parked: list = []

    async def _append_results(self, task, results, *, calls):
        self.appended.append((list(results), [c.call_id for c in calls]))

    async def _input_request_path(self, task, state, response, input_calls):
        self.parked.append([c.call_id for c in input_calls])
        return "PARKED"


async def _run(calls):
    kernel = _Kernel()
    out = await intercept_clarification(kernel, object(), object(), object(), calls)
    return kernel, out


class TestNoClarification:
    async def test_an_ordinary_turn_proceeds_to_dispatch(self):
        kernel, out = await _run([_call("c1"), _call("c2")])
        assert out is None
        assert kernel.appended == []
        assert kernel.parked == []


class TestClarificationWins:
    async def test_a_lone_clarification_parks_the_turn(self):
        kernel, out = await _run([_call("c1", CLARIFICATION_CAPABILITY_ID)])
        assert out == "PARKED"
        assert kernel.parked == [["c1"]]

    async def test_displaced_calls_are_not_silently_dropped(self):
        kernel, out = await _run(
            [
                _call("c1", CLARIFICATION_CAPABILITY_ID),
                _call("c2", "fs.read"),
                _call("c3", "execute"),
            ]
        )
        assert out == "PARKED"
        # Every displaced call got exactly one deterministic result.
        results, call_ids = kernel.appended[0]
        assert call_ids == ["c2", "c3"]
        assert len(results) == 2
        assert {r.call_id for r in results} == {"c2", "c3"}
        assert all(r.error == SUSPENDED_FOR_CLARIFICATION for r in results)
        assert not any(r.ok for r in results)

    async def test_displaced_calls_are_never_executed(self):
        kernel, _ = await _run([_call("c1", CLARIFICATION_CAPABILITY_ID), _call("c2")])
        results, _ = kernel.appended[0]
        assert all(not r.ok for r in results)

    async def test_every_call_in_the_turn_is_accounted_for(self):
        kernel, _ = await _run(
            [
                _call("c1", CLARIFICATION_CAPABILITY_ID),
                _call("c2"),
                _call("c3"),
            ]
        )
        results, _ = kernel.appended[0]
        answered = {r.call_id for r in results} | {"c1"}
        assert answered == {"c1", "c2", "c3"}

    async def test_multiple_clarifications_all_park(self):
        kernel, out = await _run(
            [
                _call("c1", CLARIFICATION_CAPABILITY_ID),
                _call("c2", CLARIFICATION_CAPABILITY_ID),
            ]
        )
        assert out == "PARKED"
        assert sorted(kernel.parked[0]) == ["c1", "c2"]
