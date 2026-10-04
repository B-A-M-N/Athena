"""Per-backend inventory probing for the execution backend catalog.

Split out of :class:`~athena.execution.backend_catalog.BackendCatalog` at a
real ownership boundary: the catalog owns *which backends are registered* and
the shape of the inventory record; this module owns how one backend is
probed and projected into that record.

Probing is where this boundary matters, because every probe is a place where a
backend can misbehave. A backend that raises from ``available()`` is reported
unavailable rather than crashing the inventory; a backend that raises from
``capabilities()`` keeps its availability and records ``capabilities_error``
so the operator can see *which* part of the backend is broken. Availability
and capability detail are therefore independent: one failing probe never
erases the other's evidence.

Nothing here selects a backend or authorizes an execution. It is a read-only
projection of what is registered and what it currently reports.
"""

from __future__ import annotations

from typing import Any

__all__ = ["probe_backend", "probe_local_backend"]


def _capabilities_payload(value: Any) -> dict[str, Any]:
    return {
        key: list(item) if isinstance(item, tuple) else item for key, item in vars(value).items()
    }


def probe_backend(backend: Any) -> dict[str, Any]:
    """Probe one registered backend into its inventory record."""
    name = getattr(backend, "name", type(backend).__name__)
    record: dict[str, Any] = {
        "id": name,
        "physical_backend": name,
        "recognized": True,
        "available": True,
        "healthy": True,
        "implementation": type(backend).__name__,
    }
    probe = getattr(backend, "available", None)
    if callable(probe):
        try:
            record["available"] = bool(probe())
        except Exception:  # rationale: a failing availability probe means unhealthy, not fatal
            record["available"] = False
    record["healthy"] = record["available"]
    capabilities = getattr(backend, "capabilities", None)
    if callable(capabilities):
        try:
            record["capabilities"] = _capabilities_payload(capabilities())
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            record["capabilities_error"] = str(exc)
    identity = getattr(backend, "environment_identity", None)
    if record["available"] and callable(identity):
        try:
            record.update(dict(identity()))
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            record["environment_identity_error"] = str(exc)
    return record


def probe_local_backend(
    backend: Any,
    *,
    runtimes: tuple[str, ...],
    local_available: bool,
) -> dict[str, Any]:
    """Project the local runtime backend, which is special-cased in the catalog.

    The local backend is always *recognized* even when no runtimes are
    present, so the operator can tell "not installed" apart from "unknown".
    Its availability still requires a runtime to be present.
    """
    name = getattr(backend, "name", "local") if backend is not None else "local"
    record: dict[str, Any] = {
        "id": "local",
        "physical_backend": name if backend is not None else "local-runtime-manager",
        "recognized": True,
        "available": local_available,
        "healthy": local_available,
        "runtime_lifetime": "athena_process",
        "reattach": False,
        "network_modes": ["allow", "deny"],
        "network_policy_effects": {"allow": "allow", "deny": "deny", "restricted": "deny"},
        "runtimes": list(runtimes),
    }
    if backend is None:
        return record
    record["implementation"] = type(backend).__name__
    probe = getattr(backend, "available", None)
    if callable(probe):
        try:
            record["available"] = bool(probe()) and local_available
        except Exception:  # rationale: a failing availability probe means unhealthy, not fatal
            record["available"] = False
        record["healthy"] = record["available"]
    capabilities = getattr(backend, "capabilities", None)
    if callable(capabilities):
        try:
            value = capabilities()
            record.update(
                {
                    "runtime_lifetime": getattr(value, "runtime_lifetime", "athena_process"),
                    "reattach": bool(getattr(value, "reattach", False)),
                    "network_modes": list(getattr(value, "network_modes", ()) or ()),
                    "network_policy_effects": dict(
                        getattr(value, "network_policy_effects", {}) or {}
                    ),
                }
            )
            record["capabilities"] = _capabilities_payload(value)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            record["capabilities_error"] = str(exc)
    return record
