"""The typed-exception to failure-fact mapping used at the worker boundary.

Split out of :func:`~athena.protocol.failure.failure_from_exception` at a real
ownership boundary: that function builds the failure fact; this module owns
*which* typed exception becomes *which* stage, kind, and severity.

The mapping is data rather than a chain of branches so it can be read and
audited as one table. That matters because this is the boundary where an
exception becomes a durable task outcome: a wrong row here mislabels the stage
of a real failure forever.

The ordering in :data:`FAILURE_CLASSES` is significant -- it is matched in
sequence, most specific first. ``RequestCancelled`` precedes the general task
errors precisely because a cancellation *is* a task-scoped event but is not
fatal; matching it later would report a normal cancellation as a failed task.

Two facts about the fallback are worth stating plainly. An unrecognised
exception is reported as a fatal ``task`` failure rather than being discarded,
because an unknown error is still a task outcome the caller must see. And
``code`` always falls back to ``"worker_failure"`` so a failure fact is never
missing the identifier a recovery policy keys on.
"""

from __future__ import annotations


from athena.protocol.errors import (
    AthenaError,
    CapabilityError,
    ExecutionError,
    ModelUnavailable,
    PolicyDenied,
    ProviderError,
    RequestCancelled,
    TaskError,
)

__all__ = ["FAILURE_CLASSES", "DEFAULT_FAILURE_CLASS"]

#: ``(exception type, stage, kind, fatal)``, matched in this order.
FAILURE_CLASSES: tuple[tuple[type[BaseException], str, str, bool], ...] = (
    (ModelUnavailable, "model_admission", "model_routing", True),
    (ProviderError, "model_provider", "model_provider", True),
    (CapabilityError, "capability", "capability", True),
    (ExecutionError, "execution", "execution", True),
    (PolicyDenied, "policy", "policy", True),
    (RequestCancelled, "task", "task", False),
    (TaskError, "task", "task", True),
    (AthenaError, "task", "task", True),
)

#: What an exception matching nothing above is reported as.
DEFAULT_FAILURE_CLASS: tuple[str, str, bool] = ("task", "task", True)

#: The code used when an exception carries none.
DEFAULT_FAILURE_CODE = "worker_failure"


def classify_exception(exc: BaseException) -> tuple[str, str, bool]:
    """Return ``(stage, kind, fatal)`` for one exception, by type only."""
    for exc_type, stage, kind, fatal in FAILURE_CLASSES:
        if isinstance(exc, exc_type):
            return stage, kind, fatal
    stage, kind, fatal = DEFAULT_FAILURE_CLASS
    return stage, kind, fatal


def failure_message(exc: BaseException) -> str:
    """The presentation-safe message for one exception."""
    return str(exc) or type(exc).__name__


def failure_code(exc: BaseException) -> str:
    """The durable code for one exception, never empty."""
    return str(getattr(exc, "code", "") or DEFAULT_FAILURE_CODE)
