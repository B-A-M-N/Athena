"""Brokering one interpreter subturn through the single inference path.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the extension observes and proposes; this module owns the single
inference call that interprets one observation.

Everything here exists to keep the subturn from becoming a second inference
authority:

* it reuses the **same RunState** (model_calls / tokens / cost / cancel), so
  subturn spend is metered against the task like any other turn;
* it routes through the **same ModelRouter** under role ``interpreter``;
* it emits exactly **one** ModelRequestStarted/Completed pair, tagged so
  `athena inspect` shows it as its own row without double-counting inference
  boundaries;
* it compiles **auxiliary context only** -- system instruction, task
  objective, and the bounded observation. No skills, memory, research,
  project blocks, transcript, or capability tool schema: a subturn
  interprets the observation it was handed, it does not mine the corpus or act
  through a tool surface;
* it does **not** append to the durable assistant history -- it is a side
  read, not a conversational turn. Any proposal it produces is dispatched
  through the canonical path, and its results land in the transcript
  normally.
"""

from __future__ import annotations

from dataclasses import replace as _dc_replace
from typing import Any

from athena.protocol.errors import RequestCancelled

__all__ = ["INTERPRETER_ROLE", "build_subturn_task"]

#: The model role a subturn is billed and routed under.
INTERPRETER_ROLE = "interpreter"


def build_subturn_task(task: Any) -> Any:
    """The task view used for one subturn: same task, interpreter role.

    The task is copied rather than mutated so the parent turn's model policy
    is untouched and a subturn cannot change the routing of the turn that
    produced it.
    """
    return _dc_replace(task, model_policy=_dc_replace(task.model_policy, role=INTERPRETER_ROLE))


async def run_interpreter_subturn(
    kernel: Any, *, context: Any, system_prompt: str, user_prompt: str
):
    """Broker one interpreter subturn and return its model response."""
    if context.cancel_requested():
        raise RequestCancelled("interpreter subturn cancelled")
    subturn_task = build_subturn_task(context.run_state.task)
    compiled = await kernel._compiler.compile_auxiliary(
        subturn_task, system=system_prompt, observation=user_prompt
    )
    selection = await kernel._select_model(subturn_task, compiled)
    return await kernel._invoke(
        subturn_task,
        context.run_state,
        selection,
        compiled,
        inference_kind="interpreter",
    )
