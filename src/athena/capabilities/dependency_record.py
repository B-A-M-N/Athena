"""Dependency installed-record construction and container targeting."""

from __future__ import annotations

import json
import platform
import re
import sys
from pathlib import Path
from typing import Any, Mapping

import importlib.metadata

from athena.execution.dependencies import (
    environment_fingerprint,
    record_manifest,
    sha256_file,
    verify_record_files,
)
from athena.protocol.messages import utcnow

__all__ = ["_container_target", "_record_installed_package", "_python_dependency_closure", "_record_node_package"]


def _container_target(root: str, target: str) -> str:
    root_path = Path(root).resolve()
    target_path = Path(target).resolve()
    try:
        relative = target_path.relative_to(root_path)
    except ValueError as exc:
        raise ValueError("dependency target escaped workspace") from exc
    return "/workspace/" + relative.as_posix()


def _record_installed_package(
    target: str,
    *,
    name: str,
    requested_version: str,
    task_id: str,
    call_id: str,
) -> dict:
    """Build a lock record from the installed distribution's own metadata."""
    normalized = name.replace("-", "_").casefold()
    distribution = next(
        (
            candidate
            for candidate in importlib.metadata.distributions(path=[target])
            if str(candidate.metadata.get("Name") or "").replace("-", "_").casefold() == normalized
        ),
        None,
    )
    if distribution is None:
        raise ValueError(f"could not find installed distribution for {name}")
    resolved_version = str(distribution.version or "")
    if not resolved_version:
        raise ValueError(f"could not resolve installed version for {name}")
    hashes, record_entry_count, record_manifest_sha256 = record_manifest(distribution)
    closure = _python_dependency_closure(target, distribution)
    runtime_identity = _runtime_identity()
    record = {
        "name": name,
        "manager": "python",
        "requested_version": requested_version or None,
        "resolved_version": resolved_version,
        "source": "python-index",
        "target": target,
        "record_hashes": hashes,
        "record_entry_count": record_entry_count,
        "record_manifest_sha256": record_manifest_sha256,
        "closure": closure,
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
            "platform": platform.platform(),
        },
        "runtime_identity": runtime_identity,
        "fingerprint_version": 2,
        "owner": {"task_id": task_id, "call_id": call_id},
        "recorded_at": utcnow().isoformat(),
    }
    record["environment_fingerprint"] = environment_fingerprint(
        [
            {
                "name": item["name"],
                "resolved_version": item["resolved_version"],
                "record_hashes": item["record_hashes"],
                "record_entry_count": item["record_entry_count"],
                "record_manifest_sha256": item["record_manifest_sha256"],
            }
            for item in closure
        ],
        runtime_identity=runtime_identity,
    )
    return record


def _python_dependency_closure(target: str, root_distribution: Any) -> list[dict[str, Any]]:
    """Capture the installed transitive closure, not just the requested root."""
    distributions = {
        str(item.metadata.get("Name") or "").replace("-", "_").casefold(): item
        for item in importlib.metadata.distributions(path=[target])
        if item.metadata.get("Name")
    }
    queue = [root_distribution]
    visited: set[str] = set()
    closure: list[dict[str, Any]] = []
    while queue:
        distribution = queue.pop(0)
        name = str(distribution.metadata.get("Name") or "").strip()
        normalized = name.replace("-", "_").casefold()
        if not name or normalized in visited:
            continue
        visited.add(normalized)
        if callable(getattr(distribution, "locate_file", None)):
            verify_record_files(distribution)
        hashes, record_entry_count, record_manifest_sha256 = record_manifest(distribution)
        closure.append(
            {
                "name": name,
                "resolved_version": str(distribution.version or ""),
                "record_hashes": hashes,
                "record_entry_count": record_entry_count,
                "record_manifest_sha256": record_manifest_sha256,
                "runtime_identity": _runtime_identity(),
            }
        )
        for raw_requirement in getattr(distribution, "requires", None) or ():
            dependency_name = _requirement_name(raw_requirement)
            dependency = distributions.get(dependency_name.replace("-", "_").casefold())
            if dependency is not None:
                queue.append(dependency)
    if not closure:
        raise ValueError("installed dependency closure is empty")
    return sorted(closure, key=lambda item: str(item["name"]).casefold())


def _requirement_name(raw_requirement: str) -> str:
    try:
        from packaging.requirements import Requirement

        return Requirement(str(raw_requirement)).name
    except (ImportError, TypeError, ValueError):
        return re.split(r"[ <>=!~;\[]", str(raw_requirement), maxsplit=1)[0].strip()


def _record_node_package(
    target: str,
    *,
    name: str,
    requested_version: str,
    task_id: str,
    call_id: str,
) -> dict:
    package_json = Path(target) / "node_modules" / Path(name) / "package.json"
    try:
        raw = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"could not find installed npm package metadata for {name}") from exc
    resolved_version = str(raw.get("version") or "")
    if not resolved_version:
        raise ValueError(f"npm package {name!r} has no resolved version")
    package_hash = _sha256_file(package_json)
    lock_path = Path(target) / "package-lock.json"
    if not lock_path.is_file():
        raise ValueError("npm package-lock.json is missing; reproducible replay is refused")
    lock_hash = _sha256_file(lock_path)
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_packages = lock_data.get("packages") if isinstance(lock_data, dict) else None
    if not isinstance(lock_packages, dict):
        raise ValueError("npm package-lock.json has no package map")
    identity = lock_packages.get(f"node_modules/{name}") or {}
    if not isinstance(identity, dict) or str(identity.get("version") or "") != resolved_version:
        raise ValueError("npm package identity does not match package-lock.json")
    return {
        "name": name,
        "manager": "node",
        "requested_version": requested_version or None,
        "resolved_version": resolved_version,
        "source": "npm-registry",
        "target": target,
        "record_hashes": [f"package.json:sha256={package_hash}"],
        "package_lock_sha256": lock_hash,
        "package_lock_identity": {
            "name": name,
            "version": resolved_version,
            "resolved": identity.get("resolved"),
            "integrity": identity.get("integrity"),
        },
        "runtime_identity": "node",
        "fingerprint_version": 2,
        "owner": {"task_id": task_id, "call_id": call_id},
        "recorded_at": utcnow().isoformat(),
    }


def _sha256_file(path: Path) -> str:
    return sha256_file(path)


def _runtime_identity() -> str:
    from athena.execution.dependencies import python_runtime_identity

    return python_runtime_identity()


def _remote_lock_record(
    *, name: str, manager: str, version: str, remote: Mapping[str, Any],
    environment_id: str, backend_name: str, request,
) -> dict[str, Any]:
    packages = remote.get("packages")
    package_record = packages[0] if isinstance(packages, list) and packages else {}
    if not isinstance(package_record, Mapping):
        raise ValueError("remote dependency returned no package manifest")
    record = {
        "name": name,
        "manager": manager,
        "requested_version": version or None,
        "resolved_version": str(package_record.get("resolved_version") or ""),
        "source": "remote-supervisor",
        "target": str(remote.get("target") or ""),
        "record_hashes": list(package_record.get("record_hashes") or []),
        "record_entry_count": int(package_record.get("record_entry_count") or 0),
        "record_manifest_sha256": str(package_record.get("record_manifest_sha256") or ""),
        "environment_fingerprint": str(remote.get("environment_fingerprint") or ""),
        "environment_id": environment_id,
        "runtime_identity": f"ssh:{backend_name}",
        "fingerprint_version": 2,
        "owner": {"task_id": request.task_id, "call_id": request.call_id},
        "recorded_at": utcnow().isoformat(),
    }
    if package_record.get("package_lock_sha256"):
        record["package_lock_sha256"] = str(package_record["package_lock_sha256"])
    return record


