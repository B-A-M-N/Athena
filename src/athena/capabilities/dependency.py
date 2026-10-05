"""Policy-controlled dependency inspection and acquisition."""

from __future__ import annotations

import importlib.util
import importlib.metadata
import json
import os
import shutil
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Protocol

from athena.protocol.capabilities import (
    CapabilityFailure,
    CapabilityFailureCode,
    CapabilityDescriptor,
    CapabilityOrigin,
    CapabilityRequest,
    CapabilityResult,
    CapabilityResultStatus,
    EffectClass,
)
from athena.execution.dependencies import resolve_dependency_environment  # noqa: F401 re-exported for test/monkeypatch compatibility
from athena.execution.dependencies import (
    dependency_environment_target,
)
from athena.execution.dependency_lock import parse_dependency_lock
from athena.protocol.execution import ExecutionRequest

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_HOST_INTERPRETER_BACKENDS = frozenset(
    {"local", "shadow", "sandbox", "sandboxed-local", "verification"}
)


class DependencyManager(Protocol):
    """Contract implemented by policy-routed dependency managers."""

    name: str

    def package_spec(self, name: str, version: str) -> str: ...

    def target(self, root: str, environment_id: str | None = None) -> str: ...


class PythonDependencyManager:
    """The first dependency manager, with no free-form shell surface."""

    name = "python"

    @staticmethod
    def package_spec(name: str, version: str) -> str:
        return f"{name}=={version}"

    @staticmethod
    def target(root: str, environment_id: str | None = None) -> str:
        return str(dependency_environment_target(root, environment_id, "python"))


class NodeDependencyManager:
    """Structured npm acquisition into a workspace-local prefix."""

    name = "node"

    @staticmethod
    def package_spec(name: str, version: str) -> str:
        if not re.fullmatch(r"(?:@[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+", name):
            raise ValueError("invalid npm package name")
        return f"{name}@{version}" if version else name

    @staticmethod
    def target(root: str, environment_id: str | None = None) -> str:
        return str(dependency_environment_target(root, environment_id, "node"))


class DependencyCapability:
    descriptor = CapabilityDescriptor(
        id="dependency",
        description=(
            "Inspect, resolve, and policy-gated install of named dependencies. "
            "Installs are workspace-local and never accept shell flags or a "
            "free-form package manager command. Operations: inspect/resolve/"
            "install/replay."
        ),
        input_schema={
            "type": "object",
            "required": ["operation", "name"],
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["inspect", "resolve", "install", "replay"],
                },
                "name": {"type": "string", "minLength": 1, "maxLength": 128},
                "manager": {"type": "string", "enum": ["python", "node"]},
                "version": {"type": "string", "maxLength": 64},
            },
            "additionalProperties": False,
        },
        effects=frozenset(
            {
                EffectClass.READ_LOCAL,
                EffectClass.EXECUTE,
                EffectClass.SPAWN_PROCESS,
                EffectClass.WRITE_LOCAL,
                EffectClass.NETWORK_WRITE,
            }
        ),
        origin=CapabilityOrigin.NATIVE,
    )

    def __init__(self, execution_manager=None) -> None:
        self._execution = execution_manager
        self._managers: dict[str, DependencyManager] = {
            "python": PythonDependencyManager(),
            "node": NodeDependencyManager(),
        }

    async def invoke(self, request: CapabilityRequest, *, context=None, **kw):
        args = dict(request.arguments or {})
        operation = str(args.get("operation") or "")
        name = str(args.get("name") or "").strip()
        manager = str(args.get("manager") or "python")
        valid_name = _NAME.fullmatch(name) or (
            manager == "node" and re.fullmatch(r"(?:@[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+", name)
        )
        if not valid_name:
            return _result(request, ok=False, error="invalid dependency name")
        dependency_manager = self._managers.get(manager)
        if dependency_manager is None:
            return _result(request, ok=False, error=f"unsupported dependency manager: {manager}")
        backend = getattr(getattr(context, "workspace", None), "execution_backend", None) or "local"
        backend_fn = getattr(self._execution, "backend", None)
        selected_backend = backend_fn(backend) if callable(backend_fn) else None
        remote_operation = getattr(selected_backend, "dependency_operation", None)
        if operation in {"inspect", "resolve"}:
            try:
                lock = _read_lock(context)
            except ValueError as exc:
                return _result(request, ok=False, error=str(exc))
            record = _lock_record(lock, name) if lock else None
            host_installed = (
                importlib.util.find_spec(name.replace("-", "_")) is not None
                if manager == "python"
                else False
            )
            remote_inventory: Mapping[str, Any] | None = None
            if backend not in _HOST_INTERPRETER_BACKENDS and callable(remote_operation):
                try:
                    remote_inventory = await remote_operation(
                        task_id=request.task_id or "dependency-inspect",
                        manager=manager,
                        name=name,
                        operation="inventory",
                        environment_id=str(_record_environment_id(record) or ""),
                    )
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    return _result(
                        request,
                        ok=False,
                        error=f"remote dependency inventory failed: {exc}",
                    )
            remote_packages = (
                remote_inventory.get("packages") if isinstance(remote_inventory, Mapping) else None
            )
            remote_package = (
                remote_packages[0]
                if isinstance(remote_packages, list)
                and remote_packages
                and isinstance(remote_packages[0], Mapping)
                else None
            )
            task_runtime_available = await self._runtime_probe(
                request, context=context, name=name, record=record, manager=manager
            )
            if remote_package is not None:
                task_runtime_available = True
            metadata = {
                "name": name,
                "installed": host_installed,
                "host_installed": host_installed,
                "task_runtime_available": task_runtime_available,
                "workspace_locked": record is not None,
                "environment": {
                    "task_execution_backend": backend,
                    "task_runtime": "host-python"
                    if backend in _HOST_INTERPRETER_BACKENDS
                    else backend,
                    "host_interpreter": sys.executable,
                },
            }
            if remote_inventory is not None:
                metadata["remote_inventory"] = dict(remote_inventory)
                metadata["installed"] = remote_package is not None
                metadata["task_runtime_available"] = remote_package is not None
            if record:
                metadata["lock"] = record
                output = f"{name}: installed ({record.get('resolved_version', 'unknown')})"
            else:
                runtime_state = (
                    "available"
                    if task_runtime_available is True
                    else "missing"
                    if task_runtime_available is False
                    else "unknown"
                )
                output = f"{name}: host={'installed' if host_installed else 'missing'}; task-runtime={runtime_state}"
            return _result(request, output=output, metadata=metadata)

        if operation != "install":
            if operation == "replay":
                from athena.capabilities.dependency_replay import _replay

                return await _replay(
                    self,
                    request,
                    context=context,
                    manager=dependency_manager,
                    name=name,
                )
            return _result(request, ok=False, error=f"unknown operation: {operation}")
        if self._execution is None or context is None:
            return _result(
                request, ok=False, error="dependency install requires execution workspace"
            )
        from athena.capabilities.dependency_local import _install_local

        return await _install_local(
            self,
            request,
            context=context,
            dependency_manager=dependency_manager,
            backend=backend,
            backend_fn=backend_fn,
            selected_backend=selected_backend,
            remote_operation=remote_operation,
            manager=manager,
            name=name,
            args=args,
            operation=operation,
        )
    async def _runtime_probe(
        self, request, *, context, name: str, record: dict | None, manager: str
    ):
        """Probe the actual task Python, rather than reporting host imports."""
        if self._execution is None or context is None:
            return None
        backend = getattr(context.workspace, "execution_backend", None) or "local"
        if backend not in _HOST_INTERPRETER_BACKENDS:
            return None
        if manager == "node":
            target = NodeDependencyManager.target(
                context.workspace.root,
                _record_environment_id(record),
            )
            source = (
                "try { require.resolve(" + repr(name) + ", {paths: [" + repr(target) + "]}); "
                "console.log('1'); } catch (_) { console.log('0'); }"
            )
            runtime = "node"
        else:
            target = PythonDependencyManager.target(
                context.workspace.root,
                _record_environment_id(record),
            )
            source = (
                "import importlib.util; "
                f"print('1' if importlib.util.find_spec({name.replace('-', '_')!r}) else '0')"
            )
            runtime = "python"
        result = await self._execution.execute(
            ExecutionRequest(
                runtime=runtime,
                source=source,
                task_id=request.task_id or "dependency-inspect",
                workspace_id=context.workspace.id,
                backend=context.workspace.execution_backend or "local",
                cwd=context.workspace.root,
                network_policy=context.workspace.network_policy,
                workspace_root=context.workspace.root,
                env={"PYTHONPATH": target} if manager == "python" and os.path.isdir(target) else {},
            )
        )
        if result.exit_code != 0:
            return False
        return result.stdout.strip().splitlines()[-1:] == ["1"]

def _lock_path(context) -> Path:
    workspace = getattr(context, "workspace", None)
    if workspace is None or not getattr(workspace, "root", None):
        raise ValueError("dependency operation requires workspace context")
    return Path(workspace.root) / ".athena" / "dependencies.lock.json"


def _read_lock(context) -> dict:
    try:
        raw = _lock_path(context).read_bytes()
    except (FileNotFoundError, OSError):
        return {}
    return parse_dependency_lock(raw)


def _lock_record(lock: dict, name: str) -> dict[str, Any] | None:
    packages = lock.get("packages") if isinstance(lock, dict) else None
    if not isinstance(packages, dict):
        return None
    wanted = name.replace("-", "_").casefold()
    for key, value in packages.items():
        if str(key).replace("-", "_").casefold() == wanted and isinstance(value, dict):
            return value
    return None


def _record_environment_id(record: Mapping[str, Any] | None) -> str | None:
    value = str((record or {}).get("environment_id") or "")
    return value or None


def _write_lock(context, record: dict) -> None:
    path = _lock_path(context)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _read_lock(context)
    packages = lock.setdefault("packages", {})
    for existing in packages.values():
        if isinstance(existing, dict) and "fingerprint_version" not in existing:
            # Preserve legacy package fingerprints while upgrading the
            # container schema for the newly recorded package.
            existing["fingerprint_version"] = 1
    lock["format"] = max(2, int(lock.get("format") or 1))
    lock["fingerprint_version"] = 2
    packages[str(record["name"])] = record
    if record.get("environment_id"):
        lock["environment_id"] = str(record["environment_id"])
    fd, tmp_name = tempfile.mkstemp(prefix="dependencies.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(lock, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _result(request, *, ok=True, output="", error=None, metadata=None):
    if ok:
        return CapabilityResult(
            request.call_id,
            request.capability_id,
            CapabilityResultStatus.OK,
            output=output,
            error=error,
            metadata=dict(metadata or {}),
        )
    return CapabilityResult.failure(
        request,
        CapabilityFailure(
            code=CapabilityFailureCode.PERMANENT_RUNTIME,
            detail=error or "operation failed",
            stage="invoke",
        ),
        output=output,
        metadata=dict(metadata or {}),
    )


def _remove_unreferenced_candidate(context, target: str, previous_lock: Mapping[str, Any]) -> None:
    """Delete a failed candidate only when it is not the active environment.

    This is the copy-on-write rollback boundary.  The active environment id
    comes from the lock snapshot taken before installation, so a manifest or
    lock failure cannot delete live executable state.
    """
    active_id = str(previous_lock.get("environment_id") or "")
    candidate_id = _record_environment_id({"environment_id": target.rsplit("/", 2)[-3] if "/" in target else ""})
    if candidate_id and candidate_id == active_id:
        return
    shutil.rmtree(target, ignore_errors=True)


__all__ = ["DependencyCapability"]
