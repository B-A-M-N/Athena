"""Local dependency install path (copy-on-write compositional rebuild)."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

from typing import Any, Mapping

from athena.capabilities.dependency import (
    _HOST_INTERPRETER_BACKENDS,
    _read_lock,
    _result,
    _write_lock,
)
from athena.capabilities.dependency import _remove_unreferenced_candidate
from athena.capabilities.dependency_install import (
    _requested_environment_id,
    _reinstall_command,
)
from athena.capabilities.dependency_record import _remote_lock_record
from athena.capabilities.dependency_record import (
    _container_target,
    _record_installed_package,
    _record_node_package,
)
from athena.protocol.execution import ExecutionRequest

__all__ = ["_install_local"]


async def _install_remote(
    request,
    *,
    manager,
    context,
    selected_backend,
    remote_operation,
    environment_id,
    backend,
    name,
    version,
):
    """Run the remote install and activate its lock on success."""
    try:
        remote = await remote_operation(
            task_id=request.task_id or "dependency",
            manager=manager,
            name=name,
            version=version,
            operation="install",
            environment_id=environment_id,
        )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        return _result(
            request, ok=False, error=f"remote dependency operation failed: {exc}"
        )
    if not bool(remote.get("ok")):
        return _result(
            request,
            ok=False,
            error=str(remote.get("error") or "remote dependency install failed"),
            metadata=dict(remote),
        )
    lock_record = _remote_lock_record(
        name=name,
        manager=manager,
        version=version,
        remote=remote,
        environment_id=environment_id,
        backend_name=getattr(selected_backend, "name", backend),
        request=request,
    )
    try:
        _write_lock(context, lock_record)
    except (OSError, TypeError, ValueError):
        return _result(
            request,
            ok=False,
            error=(
                "remote dependency candidate installed but lock recording failed; "
                "the active environment was not changed"
            ),
        )
    return _result(
        request,
        output=f"{name}: installed remotely ({lock_record['resolved_version'] or 'unknown'})",
        metadata={"remote": True, "lock": lock_record, "inventory": dict(remote)},
    )


async def _install_local(
    self,
    request,
    *,
    context,
    dependency_manager,
    backend,
    backend_fn,
    selected_backend,
    remote_operation,
    manager,
    name,
    args,
    operation,
):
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
    if manager not in supported_managers:
        return _result(
            request,
            ok=False,
            error=(
                f"dependency {operation} is unsupported for execution backend {backend!r}; "
                f"backend supports: {', '.join(supported_managers) or 'none'}"
            ),
        )
    root = context.workspace.root
    version = str(args.get("version") or "")
    try:
        lock = _read_lock(context)
    except ValueError as exc:
        return _result(request, ok=False, error=str(exc))
    environment_id = _requested_environment_id(lock, manager, name, version)

    if backend not in _HOST_INTERPRETER_BACKENDS and callable(remote_operation):
        return await _install_remote(
            request,
            manager=manager,
            context=context,
            selected_backend=selected_backend,
            remote_operation=remote_operation,
            environment_id=environment_id,
            backend=backend,
            name=name,
            version=version,
        )
    target = dependency_manager.target(root, environment_id)
    Path(target).mkdir(parents=True, exist_ok=True)
    command_target = target
    if backend == "container":
        command_target = _container_target(root, target)
    package = dependency_manager.package_spec(name, version) if version else name
    if manager == "python":
        executable = sys.executable if backend in _HOST_INTERPRETER_BACKENDS else "python3"
        source = (
            f"{shlex.quote(executable)} -m pip install --disable-pip-version-check --no-input "
            f"--target {shlex.quote(command_target)} {shlex.quote(package)}"
        )
    else:
        source = (
            f"npm install --ignore-scripts --no-audit --no-fund --prefix {shlex.quote(command_target)} "
            f"{shlex.quote(package)}"
        )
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
    ok = result.exit_code == 0
    installed_lock_record: dict[str, Any] | None = None
    lock_error = None
    if ok:
        # Compositional rebuild: the candidate environment must contain
        # every locked root for this manager, not just the newly requested
        # one. Reconstruct the earlier roots into the same target so the
        # sealed environment matches the lock's full package map.
        for previous_name, previous_record in sorted((lock.get("packages") or {}).items()):
            if not isinstance(previous_record, Mapping):
                continue
            if str(previous_record.get("manager") or "") != manager:
                continue
            previous_id = str(previous_record.get("environment_id") or "")
            if previous_id and previous_id == environment_id:
                continue
            try:
                rebuild = await self._execution.execute(
                    ExecutionRequest(
                        runtime="shell",
                        source=_reinstall_command(
                            dependency_manager,
                            target=target,
                            record=previous_record,
                        ),
                        task_id=request.task_id or "dependency",
                        workspace_id=context.workspace.id,
                        backend=context.workspace.execution_backend or "local",
                        cwd=root,
                        network_policy=context.workspace.network_policy,
                        workspace_root=root,
                    )
                )
                if rebuild.exit_code != 0:
                    raise RuntimeError(
                        rebuild.stderr or "previous dependency reconstruction failed"
                    )
            except (OSError, RuntimeError, ValueError) as exc:
                _remove_unreferenced_candidate(context, target, lock)
                return _result(
                    request,
                    ok=False,
                    error=f"dependency environment rebuild failed: {exc}",
                )
        try:
            installed_lock_record = (
                _record_installed_package(
                    target,
                    name=name,
                    requested_version=version,
                    task_id=request.task_id or "dependency",
                    call_id=request.call_id,
                )
                if manager == "python"
                else _record_node_package(
                    target,
                    name=name,
                    requested_version=version,
                    task_id=request.task_id or "dependency",
                    call_id=request.call_id,
                )
            )
            installed_lock_record["environment_id"] = environment_id
            _write_lock(context, installed_lock_record)
        except (OSError, TypeError, ValueError):
            # The package may have been installed, but a successful
            # acquisition without a reproducibility record is not a
            # successful Athena dependency operation. Remove only the
            # unreferenced candidate environment; the active lock and
            # environment were never modified.
            _remove_unreferenced_candidate(context, target, lock)
            lock_error = "dependency install failed and was rolled back"
            ok = False
    return _result(
        request,
        ok=ok,
        output=result.stdout,
        error=None if ok else lock_error or result.stderr or "dependency install failed",
        metadata={
            "exit_code": result.exit_code,
            "package": package,
            "target": target,
            **({"lock": installed_lock_record} if installed_lock_record else {}),
        },
    )
