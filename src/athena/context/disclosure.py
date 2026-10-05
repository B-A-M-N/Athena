"""Progressive capability disclosure for one compiled turn.

Split out of :mod:`athena.context.retrieval` at a real ownership boundary:
retrieval assembles context; this module decides which of the *visible*
capabilities a turn actually sees.

The disclosure contract has two rules that are easy to break accidentally:

* **Reflection stays visible on every work-bearing surface.** Precomputation
  may shrink what is shown by default, but it may not decide what Athena is
  allowed to look for — so ``capabilities`` is re-added to every selection
  that can still do work.
* **A search miss falls back, it does not fail closed.** A miss on an
  action-shaped turn keeps reflection plus the smallest need-compatible
  primitives visible, so ordinary work does not require a discovery
  round-trip merely because lexical search did not recognize the wording.
  The fallback never expands into the full registry, and only turns that are
  *definitely* response-only compile without a working surface.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from athena.context.fallback import fallback_bundle_ids as _fallback_bundle_ids
from athena.context.scoring import DEFAULT_FALLBACK_BUNDLE as _DEFAULT_FALLBACK_BUNDLE
from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.errors import CapabilityReadinessError
from athena.protocol.evidence import WorkIntent
from athena.protocol.tasks import TaskSpec, capability_id_permitted, effective_work_intent
from athena.strategy import is_explicit_response_turn

__all__ = [
    "REFLECTION_CAPABILITY_ID",
    "CapabilityDisclosureInputs",
    "load_capability_surface",
    "ensure_reflection_visible",
    "fallback_bundle",
    "select_relevant_capabilities",
]

#: The reflection affordance that must remain reachable on every working turn.
REFLECTION_CAPABILITY_ID = "capabilities"


@dataclass(frozen=True)
class CapabilityDisclosureInputs:
    """Structured inputs that govern capability fallback disclosure.

    The natural-language objective is a ranking signal; these fields are the
    authority for what a miss must keep visible.
    """

    work_class: Any | None
    work_intent: WorkIntent | None
    exact_capability_ids: tuple[str, ...]
    capability_needs: tuple[Mapping[str, Any], ...]
    discovery_gaps: tuple[Mapping[str, Any], ...]


def _disclosure_inputs_from_task(task: TaskSpec) -> CapabilityDisclosureInputs:
    """Derive structured disclosure inputs from the task contract."""
    plan = getattr(task, "execution_plan", None)
    work_class = getattr(plan, "work_class", None) if plan is not None else None
    work_intent = effective_work_intent(task)
    metadata = task.metadata or {}
    capability_needs = tuple(
        item
        for item in (metadata.get("_capability_needs", ()) or ())
        if isinstance(item, Mapping)
    )
    discovery_gaps = tuple(
        item
        for item in (metadata.get("_discovery_gaps", ()) or ())
        if isinstance(item, Mapping)
    )
    exact_ids = tuple(
        dict.fromkeys(
            str(item.get("required_capability") or "")
            for item in (*capability_needs, *discovery_gaps)
            if item.get("required_capability")
        )
    )
    return CapabilityDisclosureInputs(
        work_class=work_class,
        work_intent=work_intent if isinstance(work_intent, WorkIntent) else None,
        exact_capability_ids=exact_ids,
        capability_needs=capability_needs,
        discovery_gaps=discovery_gaps,
    )


def is_definite_response_turn(task: TaskSpec) -> bool:
    """Return whether the task is structurally a response-only turn.

    A structured WorkIntent of RESPONSE is authoritative. Without a plan or
    intent, the lexical fallback remains as a conservative bridge (audit
    item 14: ranking signal only, not the authority).
    """
    if effective_work_intent(task) is WorkIntent.RESPONSE:
        return True
    # A typed non-RESPONSE intent is authoritative: no lexical fallback may
    # classify it as a response-only turn.
    if effective_work_intent(task) is not None:
        return False
    return is_explicit_response_turn(task.objective)


def is_action_turn(task: TaskSpec) -> bool:
    """Return whether the task is structurally a work-bearing turn."""
    intent = effective_work_intent(task)
    intent_value = getattr(intent, "value", None)
    if intent_value == "response":
        return False
    if intent_value in (
        "execution",
        "mutation",
        "external_action",
        "artifact",
        "observation",
    ):
        return True
    return not is_explicit_response_turn(task.objective)


def ensure_reflection_visible(
    selected: list[CapabilityDescriptor],
    descriptors: list[CapabilityDescriptor],
) -> list[CapabilityDescriptor]:
    """Keep the ``capabilities`` reflection affordance on every work-bearing surface.

    The compiled working set is small, but reflection must always remain
    available on turns that can work, so the model can expand the surface
    without a discovery round-trip failing closed.
    """
    if any(descriptor.id == REFLECTION_CAPABILITY_ID for descriptor in selected):
        return selected
    reflection = next((item for item in descriptors if item.id == REFLECTION_CAPABILITY_ID), None)
    if reflection is None:
        return selected
    return [*selected, reflection]


_INTENT_FALLBACK_BUNDLES: dict[str, tuple[str, ...]] = {
    WorkIntent.EXECUTION.value: ("fs", "execute"),
    WorkIntent.MUTATION.value: ("fs", "execute"),
    WorkIntent.EXTERNAL_ACTION.value: ("execute",),
    WorkIntent.ARTIFACT.value: ("fs",),
    WorkIntent.OBSERVATION.value: ("memory", "session_search"),
}


def fallback_bundle(
    descriptors: list[CapabilityDescriptor],
    task: TaskSpec,
) -> list[CapabilityDescriptor]:
    """Assemble the smallest need-compatible fallback surface for a miss.

    Structured inputs are the authority: exact required capability IDs and
    typed work intent select the primitives.  Lexical objective analysis is
    a legacy signal used only for unclassified tasks.  The bundle always
    leads with the reflection affordance and stays far below the full
    registry.
    """
    available = {descriptor.id for descriptor in descriptors}
    inputs = _disclosure_inputs_from_task(task)
    # Structured exact requirements first, then typed intent, then lexical.
    needed: list[str] = list(inputs.exact_capability_ids)
    for capability_id in _INTENT_FALLBACK_BUNDLES.get(
        inputs.work_intent.value if inputs.work_intent is not None else "", ()
    ):
        if capability_id not in needed:
            needed.append(capability_id)
    if not inputs.exact_capability_ids and inputs.work_intent is None:
        for capability_id in _fallback_bundle_ids(task.objective):
            if capability_id not in needed:
                needed.append(capability_id)
    bundle: list[CapabilityDescriptor] = []
    for capability_id in needed:
        if capability_id in available:
            descriptor = next((item for item in descriptors if item.id == capability_id), None)
            if descriptor is not None:
                bundle.append(descriptor)
    # If the need-scoped bundle matched nothing this workspace exposes (e.g. a
    # research ask in a repo with no research capability), fall back to the
    # default workspace-observation bundle rather than shipping reflection
    # alone -- a bare affordance is not a way to look.
    primitives = [item for item in bundle if item.id != REFLECTION_CAPABILITY_ID]
    if not primitives and inputs.work_intent is None:
        for capability_id in _DEFAULT_FALLBACK_BUNDLE:
            if capability_id in available:
                descriptor = next((item for item in descriptors if item.id == capability_id), None)
                if descriptor is not None and all(item.id != descriptor.id for item in bundle):
                    bundle.append(descriptor)
    if not any(descriptor.id == REFLECTION_CAPABILITY_ID for descriptor in bundle):
        reflection = next(
            (item for item in descriptors if item.id == REFLECTION_CAPABILITY_ID), None
        )
        if reflection is not None:
            bundle.append(reflection)
    return bundle


async def select_relevant_capabilities(
    *,
    search: Any,
    descriptors: list[CapabilityDescriptor],
    task: TaskSpec | None,
    principal_id: str,
    capability_limit: int,
    on_degradation,
) -> tuple[list[CapabilityDescriptor], dict[str, dict[str, Any]], str]:
    """Progressively disclose relevant affordances when the fabric supports search.

    Returns ``(descriptors, records, discovery_state)``.  A registry without
    ``search`` simply exposes its normal descriptor list unchanged.
    """
    policy = task.capability_policy if task is not None else None
    permitted = [
        descriptor for descriptor in descriptors if capability_id_permitted(descriptor.id, policy)
    ]
    if search is None or task is None or not task.objective:
        return permitted, {}, "resolved" if permitted else "degraded"

    def _run(mode: str | None = None) -> Any:
        kwargs = {
            "task_id": task.id,
            "project_id": task.workspace.id if task.workspace else None,
            "user_id": principal_id,
            "limit": capability_limit,
            "workspace": task.workspace,
        }
        if mode is not None:
            kwargs["mode"] = mode
        result = search(task.objective, **kwargs)
        return result

    def _collect(rows: Any, pass_name: str) -> dict[str, dict[str, Any]]:
        return {
            str(item.get("id")): {**item, "discovery_pass": pass_name}
            for item in (rows or ())
            if isinstance(item, Mapping)
            and item.get("id")
            and capability_id_permitted(str(item.get("id")), policy)
        }

    try:
        result = _run()
        if inspect.isawaitable(result):
            result = await result
        records = _collect(result, "primary")
    except Exception as exc:
        on_degradation("capabilities", exc)
        if is_action_turn(task):
            return fallback_bundle(permitted, task), {}, "degraded"
        return [], {}, "degraded"

    ids = set(records)
    if not ids:
        # Bounded broader second pass before the foundational fallback (audit
        # item 13): lower the description threshold once rather than jumping
        # straight to a minimal bundle.
        try:
            broad_result = _run("explicit_reflection_search")
            if inspect.isawaitable(broad_result):
                broad_result = await broad_result
            broad_records = _collect(broad_result, "broad")
        except Exception:
            broad_records = {}
        if broad_records:
            broad_selected = [
                descriptor for descriptor in permitted if descriptor.id in broad_records
            ]
            if broad_selected:
                return (
                    ensure_reflection_visible(broad_selected, permitted),
                    broad_records,
                    "resolved_broad",
                )
        if is_action_turn(task):
            return fallback_bundle(permitted, task), {}, "miss"
        return [], {}, "miss"

    selected = [descriptor for descriptor in permitted if descriptor.id in ids]
    if not selected and is_action_turn(task):
        return fallback_bundle(permitted, task), {}, "miss"
    if selected and is_action_turn(task):
        selected = ensure_reflection_visible(selected, permitted)
    return selected, records, "resolved" if selected else "miss"


async def load_capability_surface(
    *,
    registry: Any,
    descriptors: list[CapabilityDescriptor] | None,
    task: TaskSpec | None,
    principal_id: str,
    capability_limit: int,
    on_degradation,
    require_tools: bool = False,
    to_affordance,
) -> tuple[tuple[CapabilityDescriptor, ...], tuple[Any, ...], str]:
    """Resolve the policy-permitted, disclosed capability surface for a turn.

    Handles registries with and without a descriptor-list method, including
    small test doubles that do not accept the overlay selectors.  A
    tool-required turn with no permitted surface raises rather than compiling
    an empty tool schema.
    """
    if registry is None:
        return (), (), "degraded"
    if descriptors is not None:
        selected, records, discovery_state = await select_relevant_capabilities(
            search=getattr(registry, "search", None),
            descriptors=descriptors,
            task=task,
            principal_id=principal_id,
            capability_limit=capability_limit,
            on_degradation=on_degradation,
        )
        if selected:
            return (
                tuple(selected),
                tuple(to_affordance(d, records.get(d.id)) for d in selected),
                discovery_state,
            )
        if require_tools:
            raise CapabilityReadinessError(
                "tool-required task has no policy-permitted capability surface"
            )
        return (), (), discovery_state

    for name in ("list_descriptors", "list_available", "list_capabilities"):
        method = getattr(registry, name, None)
        if method is None:
            continue
        try:
            result = method(
                task_id=task.id if task is not None else None,
                project_id=(task.workspace.id if task and task.workspace else None),
                user_id=principal_id,
            )
        except TypeError:
            # Small test doubles and legacy registries do not accept the
            # overlay selectors; they still expose the global surface.
            result = method()
        if inspect.isawaitable(result):
            result = await result
        policy = task.capability_policy if task is not None else None
        permitted = [
            d
            for d in (result or ())
            if isinstance(d, CapabilityDescriptor) and capability_id_permitted(d.id, policy)
        ]
        selected, records, discovery_state = await select_relevant_capabilities(
            search=getattr(registry, "search", None),
            descriptors=permitted,
            task=task,
            principal_id=principal_id,
            capability_limit=capability_limit,
            on_degradation=on_degradation,
        )
        if selected:
            return (
                tuple(selected),
                tuple(to_affordance(d, records.get(d.id)) for d in selected),
                discovery_state,
            )
        if require_tools:
            objective = task.objective if task is not None else ""
            raise CapabilityReadinessError(
                "tool-required task has no policy-permitted capability surface "
                f"(registry={name}, objective={objective!r})"
            )
        return (), (), discovery_state
    if require_tools:
        raise CapabilityReadinessError(
            "tool-required task cannot discover a policy-permitted capability surface: "
            "registry exposes no descriptor-list method"
        )
    return (), (), "degraded"
