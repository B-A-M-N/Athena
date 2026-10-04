"""Typed ports consumed by :class:`InferenceBroker`.

The broker is a subordinate mechanism: the kernel decides WHEN inference
happens; these ports carry only the capabilities required to implement HOW.
Replacing whole-kernel references with these explicit contracts removes the
broker's access to unrelated kernel state and makes third-party substitutes
safe without private-attribute reachthrough.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable

from athena.models.router import ModelRouter

if TYPE_CHECKING:
    pass


def trusted_cache_namespace(ports: "InferencePorts", task: Any = None) -> str:
    """The cache partition a bundle treats as trusted.

    Resolved through the bundle so a caller-supplied namespace can never
    become authority.  With no resolver the default principal applies.
    """
    resolver = ports.cache_namespace_resolver
    if resolver is not None:
        return str(resolver(task))
    from athena.protocol.policy import DEFAULT_PRINCIPAL_ID

    return DEFAULT_PRINCIPAL_ID


__all__ = [
    "trusted_cache_namespace",
    "InferenceFaultHook",
    "InferencePorts",
    "ModelSink",
    "ModelSource",
    "TokenSink",
]


@runtime_checkable
class BudgetPort(Protocol):
    """Subset of :class:`BudgetTracker` required by inference mechanics.

    Declared to match the tracker's real signatures.  An earlier, stricter
    and shorter declaration hid genuine call-surface drift behind the
    untyped kernel-shaped shim, so utility inference type-checked against a
    contract no implementation satisfied.
    """

    async def remaining(self, task_id: str) -> Mapping[str, Any]: ...

    async def reserve_model_cost(
        self, task_id: str, amount: Any, *, reservation_id: str | None = None
    ) -> None: ...

    async def release_model_cost(
        self, task_id: str, amount: Any | None = None, *, reservation_id: str | None = None
    ) -> None: ...

    async def reconcile_model_cost(self, task_id: str, *, reserved: Any, actual: Any) -> None: ...

    async def apply_model_accounting(self, *args: Any, **kwargs: Any) -> None: ...

    def consume(self, task_id: str, usage: Any = None, **kwargs: Any) -> None: ...

    def model_call_lease(self, task_id: str) -> Any: ...


@runtime_checkable
class ModelSource(Protocol):
    """Subset of :class:`ProviderRegistry` required by inference mechanics."""

    def provider_for(self, provider_name: str) -> Any: ...

    def model_profile_for(self, provider: str, model: str) -> Any: ...

    def profile_for(self, provider: str) -> Any: ...


@runtime_checkable
class ModelResponseStorePort(Protocol):
    """Subset of the durable model-response receipt authority.

    Every method the broker's attempt/reconciliation path calls is declared
    here.  A narrower protocol would push the real call surface behind
    ``getattr`` and hide genuine authority drift from the type checker.
    """

    async def prepare(self, *args: Any, **kwargs: Any) -> dict[str, Any]: ...

    async def complete(self, *args: Any, **kwargs: Any) -> Any: ...

    async def fail(self, *, attempt_id: str) -> bool: ...

    async def get_receipt(
        self, *, task_id: str, request_fingerprint: str
    ) -> dict[str, Any] | None: ...

    def response_from_row(self, row: Mapping[str, Any]) -> Any: ...

    async def list_unreleased_reservations(self, task_id: str) -> list[dict[str, Any]]: ...

    async def mark_accounting_applied(self, *, attempt_id: str) -> bool: ...

    async def mark_attempt_reservation_released(self, attempt_id: str) -> None: ...

    async def mark_budget_accounted(self, *, attempt_id: str) -> bool: ...

    async def mark_provider_outcome_unknown(self, *, attempt_id: str) -> bool: ...

    async def mark_provider_usage_completed(self, *, attempt_id: str) -> bool: ...

    async def mark_reservation_applied(self, *, attempt_id: str) -> bool: ...

    async def mark_reservation_released(self, *, attempt_id: str) -> bool: ...

    async def set_actual_usage(self, *args: Any, **kwargs: Any) -> Any: ...

    async def set_provider_usage_id(self, *, attempt_id: str, provider_usage_id: str) -> None: ...


@runtime_checkable
class ProviderUsagePort(Protocol):
    """Subset of the durable provider-usage authority."""

    async def record_attempt(self, *args: Any, **kwargs: Any) -> str: ...

    async def record_completion(self, *args: Any, **kwargs: Any) -> None: ...


@runtime_checkable
class EventEmitter(Protocol):
    """Append one durable inference lifecycle event."""

    async def append_event(
        self,
        type_: str,
        payload: dict[str, Any],
        *,
        task_id: str | None,
        session_id: str | None = None,
    ) -> Any: ...


TokenSink = Callable[[str], Any]
ModelSink = Callable[[str], Any]
InferenceFaultHook = Callable[[str], Any]


@dataclass(frozen=True)
class InferencePorts:
    """Immutable capability bundle handed to one :class:`InferenceBroker`."""

    #: The single model-routing authority.  Required: a bundle without one
    #: cannot select a model, and the broker never constructs a second.
    router: ModelRouter
    registry: ModelSource | None = None
    budgets: BudgetPort | None = None
    responses: ModelResponseStorePort | None = None
    provider_usage: ProviderUsagePort | None = None
    events: EventEmitter | None = None
    token_sink: TokenSink | None = None
    model_sink: ModelSink | None = None
    fault_hook: InferenceFaultHook | None = None
    cache_namespace_resolver: Callable[[Any], str] | None = None
    prefix_trackers: dict[tuple[str, str, str], Any] | None = None
    utility_model_semaphore: Any = None
    #: Kernel-owned context compiler seam; fallback planning narrows context
    #: through it rather than the broker inventing a second compiler.
    compiler_owner: Any = None
    #: Kernel-owned prefix observation seam.  The attempt path must observe
    #: each provider attempt through the kernel's single seam so it stays
    #: countable exactly once per attempt.
    prefix_observer: Any = None
