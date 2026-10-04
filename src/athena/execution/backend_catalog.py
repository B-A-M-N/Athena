"""Backend catalog and health inventory for the execution manager.

Subordinate to :class:`athena.execution.manager.ExecutionManager`. This module
owns the read-only inventory surface: listing backends, health/probe status,
and capability descriptors. It does not select the backend for an execution
(that stays on the manager), and it does not authorize or run anything.
"""

from __future__ import annotations

from typing import Any, Mapping

from athena.execution.backend import ExecutionBackend
from athena.execution.backend_probe import probe_backend, probe_local_backend
from athena.execution.passport_binding import bind_passport, proof_fields

__all__ = ["BackendCatalog"]


class BackendCatalog:
    """Track registered backends and expose health/capability inventory."""

    def __init__(self) -> None:
        self._backends: dict[str, ExecutionBackend] = {}
        self._passports: dict[str, dict[str, Any]] = {}

    def register(self, backend: ExecutionBackend) -> None:
        name = getattr(backend, "name", type(backend).__name__)
        self._backends[name] = backend

    @property
    def backends(self) -> dict[str, ExecutionBackend]:
        return self._backends

    def set_passport(
        self,
        backend: str,
        passport: Mapping[str, Any],
        *,
        expected_release_sha: str | None = None,
        expected_release_run_id: str | None = None,
        expected_environment: Mapping[str, Any] | None = None,
    ) -> None:
        self._passports[backend] = bind_passport(
            passport,
            backend=backend,
            expected_release_sha=expected_release_sha,
            expected_release_run_id=expected_release_run_id,
            expected_environment=expected_environment,
        )

    def get_passport(self, name: str) -> dict[str, Any] | None:
        return self._passports.get(name)

    def get(self, name: str) -> ExecutionBackend | None:
        return self._backends.get(name)

    def names(self) -> list[str]:
        return sorted(self._backends)

    def status(
        self,
        *,
        local_backend: ExecutionBackend | None = None,
        available_runtimes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return availability for the full backend inventory."""
        runtimes = tuple(available_runtimes or ())
        result = [
            {
                **probe_local_backend(
                    local_backend,
                    runtimes=runtimes,
                    local_available=bool(runtimes),
                ),
                **proof_fields(
                    self._passports,
                    getattr(local_backend, "name", "local")
                    if local_backend is not None
                    else "local",
                ),
            }
        ]
        if local_backend is not None:
            passport = self._passports.get(getattr(local_backend, "name", "local"))
            if passport is not None:
                result[0]["passport"] = dict(passport)
        for name, backend in sorted(self._backends.items()):
            record = probe_backend(backend)
            record.update(proof_fields(self._passports, name))
            passport = self._passports.get(name)
            if passport is not None:
                record["passport"] = dict(passport)
            result.append(record)
        return result
