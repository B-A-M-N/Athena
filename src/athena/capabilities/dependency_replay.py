"""Dependency locked replay through the governed executor."""

from __future__ import annotations

import shlex
from typing import Any

from pathlib import Path
import sys

from athena.capabilities.dependency import (
    DependencyManager,
    _HOST_INTERPRETER_BACKENDS,
    _lock_path,
    _lock_record,
)
from athena.capabilities.dependency import (
_read_lock,
_record_environment_id,
_result,
)
from athena.capabilities.dependency_record import _container_target, _record_node_package
from athena.execution.dependencies import (
resolve_dependency_environment,
)
from athena.execution.dependencies import DependencyRequirement
from athena.protocol.capabilities import CapabilityRequest
from athena.protocol.execution import ExecutionRequest

__all__ = ["_replay"]


def _verify_node_replay(request, record, target, result, expected_hashes):
    """Verify an npm/node replay against its locked hashes."""
    try:
        node_verified = _record_node_package(
            target,
            name=str(record.get("name") or ""),
            requested_version=str(record.get("requested_version") or ""),
            task_id=request.task_id or "dependency",
            call_id=request.call_id,
        )
        if expected_hashes and sorted(node_verified["record_hashes"]) != expected_hashes:
            raise ValueError("npm package metadata hash mismatch")
        expected_lock_hash = str(record.get("package_lock_sha256") or "")
        if (
            expected_lock_hash
            and node_verified.get("package_lock_sha256") != expected_lock_hash
        ):
            raise ValueError("npm package-lock.json hash mismatch")
    except (OSError, TypeError, ValueError) as exc:
        return _result(
            request,
            ok=False,
            output=result.stdout,
            error=f"dependency replay verification failed: {exc}",
            metadata={"exit_code": result.exit_code, "target": target},
        )
    return None


async def _replay(
    self,
    request: CapabilityRequest,
    *,
    context: Any,
    manager: DependencyManager,
    name: str,
):
    """Replay one exact lock entry through the governed executor."""
    if self._execution is None or context is None:
        return _result(
            request, ok=False, error="dependency replay requires execution workspace"
        )
    backend = getattr(context.workspace, "execution_backend", None) or "local"
    capabilities_fn = getattr(self._execution, "backend_capabilities", None)
    capabilities = (
        capabilities_fn(backend)
        if callable(capabilities_fn)
        else {"dependency_installation": ("python",) if backend == "local" else ()}
    )
    supported_managers = (
        tuple(getattr(capabilities, "dependency_installation", ()))
        if not isinstance(capabilities, dict)
        else tuple(capabilities.get("dependency_installation", ()))
    )
    if manager.name not in supported_managers:
        return _result(
            request,
            ok=False,
            error=(
                f"dependency replay is unsupported for execution backend {backend!r}; "
                f"backend supports: {', '.join(supported_managers) or 'none'}"
            ),
        )
    try:
        lock = _read_lock(context)
    except ValueError as exc:
        return _result(request, ok=False, error=str(exc))
    record = _lock_record(lock, name)
    if record is None:
        return _result(request, ok=False, error=f"dependency {name!r} is not in the lock")
    if str(record.get("manager") or "") != manager.name:
        return _result(
            request, ok=False, error="locked dependency manager does not match request"
        )
    version = str(record.get("resolved_version") or "")
    backend_fn = getattr(self._execution, "backend", None)
    selected_backend = backend_fn(backend) if callable(backend_fn) else None
    remote_operation = getattr(selected_backend, "dependency_operation", None)
    if backend not in _HOST_INTERPRETER_BACKENDS and callable(remote_operation):
        try:
            remote = await remote_operation(
                task_id=request.task_id or "dependency",
                manager=manager.name,
                name=name,
                version=version,
                operation="verify",
                environment_id=str(record.get("environment_id") or ""),
                expected={
                    "environment_fingerprint": record.get("environment_fingerprint"),
                    "record_entry_count": record.get("record_entry_count"),
                    "record_manifest_sha256": record.get("record_manifest_sha256"),
                },
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            return _result(
                request, ok=False, error=f"remote dependency verification failed: {exc}"
            )
        if not bool(remote.get("ok")):
            return _result(
                request,
                ok=False,
                error=str(remote.get("error") or "remote dependency verification failed"),
                metadata=dict(remote),
            )
        return _result(
            request,
            output=f"{name}: remote dependency verified",
            metadata={"remote": True, "inventory": dict(remote), "lock": dict(record)},
        )
    expected_hashes = sorted(str(item) for item in record.get("record_hashes") or ())
    if not version or not expected_hashes:
        return _result(
            request,
            ok=False,
            error="lock entry lacks a resolved version or content hashes; replay refused",
        )
    root = str(context.workspace.root)
    target = manager.target(root, _record_environment_id(record))
    Path(target).mkdir(parents=True, exist_ok=True)
    command_target = target
    if backend == "container":
        command_target = _container_target(root, target)
    if manager.name == "python":
        executable = sys.executable if backend in _HOST_INTERPRETER_BACKENDS else "python3"
        locked_closure = record.get("closure")
        replay_packages = (
            locked_closure if isinstance(locked_closure, list) and locked_closure else [record]
        )
        package_specs = " ".join(
            shlex.quote(manager.package_spec(package_name, package_version))
            for item in replay_packages
            for package_name, package_version in [
                (
                    str(item.get("name") or (name if item is record else "")),
                    str(item.get("resolved_version") or ""),
                )
            ]
            if package_name and package_version
        )
        source = (
            f"{shlex.quote(executable)} -m pip install --disable-pip-version-check --no-input --no-deps "
            f"--upgrade --target {shlex.quote(command_target)} "
            f"{package_specs}"
        )
    else:
        source = f"npm ci --ignore-scripts --no-audit --no-fund --prefix {shlex.quote(command_target)}"
    result = await self._execution.execute(
        ExecutionRequest(
            runtime="shell",
            source=source,
            task_id=request.task_id or "dependency",
            workspace_id=context.workspace.id,
            backend=context.workspace.execution_backend or "local",
            cwd=root,
            network_policy=context.workspace.network_policy,
            workspace_root=root,
        )
    )
    if result.exit_code != 0:
        return _result(
            request,
            ok=False,
            output=result.stdout,
            error=result.stderr or "dependency replay failed",
            metadata={"exit_code": result.exit_code, "target": target},
        )
    if manager.name == "node":
        node_error = _verify_node_replay(request, record, target, result, expected_hashes)
        if node_error is not None:
            return node_error
        return _result(
            request,
            output=result.stdout,
            metadata={
                "exit_code": result.exit_code,
                "target": target,
                "manager": manager.name,
                "lock": dict(record),
                "environment": {"target": target, "manager": manager.name},
            },
        )
    try:
        environment = resolve_dependency_environment(
            root,
            (
                DependencyRequirement(
                    name=name,
                    manager=manager.name,
                    version=version,
                ),
            ),
            expected_fingerprint=record.get("environment_fingerprint"),
        )
    except (OSError, TypeError, ValueError) as exc:
        return _result(
            request,
            ok=False,
            output=result.stdout,
            error=f"dependency replay verification failed: {exc}",
            metadata={"exit_code": result.exit_code, "target": target},
        )
    return _result(
        request,
        output=result.stdout,
        metadata={
            "exit_code": result.exit_code,
            "target": target,
            "manager": manager.name,
            "lock": dict(record),
            "environment": environment.to_metadata(),
            "provenance": {
                "task_id": request.task_id,
                "call_id": request.call_id,
                "lock_source": str(_lock_path(context)),
            },
        },
    )
