"""Immutable, secret-free candidate execution-environment evidence."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from athena.execution.environment import ProjectEnvironmentFingerprint
from athena.project.profile import ProjectInspector
from athena.protocol.tasks import WorkspaceSpec

__all__ = ["EnvironmentPassport", "build_environment_passport"]

_LANGUAGE_TOOLCHAINS = {
    "Python": ("python",),
    "JavaScript": ("node",),
    "TypeScript": ("node",),
    "Rust": ("cargo", "rustc"),
    "Go": ("go",),
    "Java": ("java",),
    "Kotlin": ("java",),
    "Ruby": ("ruby",),
    "PHP": ("php",),
}


@dataclass(frozen=True)
class EnvironmentPassport:
    candidate_id: str
    snapshot_generation: str
    execution_backend: str
    toolchains: Mapping[str, str]
    required_toolchains: tuple[str, ...]
    dependency_locks: Mapping[str, str]
    dependency_environment: Mapping[str, Any]
    git: Mapping[str, Any]
    permitted_external_services: tuple[str, ...]
    available: bool
    remediation: str
    git_metadata_required: bool = False
    git_metadata_available: bool = False

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            self.to_record(include_fingerprint=False),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(payload).hexdigest()

    def to_record(self, *, include_fingerprint: bool = True) -> dict[str, Any]:
        record = {
            **asdict(self),
            "toolchains": dict(self.toolchains),
            "required_toolchains": list(self.required_toolchains),
            "dependency_locks": dict(self.dependency_locks),
            "dependency_environment": dict(self.dependency_environment),
            "git": dict(self.git),
            "permitted_external_services": list(self.permitted_external_services),
            "git_metadata_required": self.git_metadata_required,
            "git_metadata_available": self.git_metadata_available,
        }
        if include_fingerprint:
            record["fingerprint"] = self.fingerprint
        return record

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "EnvironmentPassport":
        stored_fingerprint = record.get("fingerprint")
        passport = cls(
            candidate_id=str(record["candidate_id"]),
            snapshot_generation=str(record["snapshot_generation"]),
            execution_backend=str(record["execution_backend"]),
            toolchains=dict(record.get("toolchains") or {}),
            required_toolchains=tuple(record.get("required_toolchains") or ()),
            dependency_locks=dict(record.get("dependency_locks") or {}),
            dependency_environment=dict(record.get("dependency_environment") or {}),
            git=dict(record.get("git") or {}),
            permitted_external_services=tuple(record.get("permitted_external_services") or ()),
            available=bool(record.get("available")),
            remediation=str(record.get("remediation") or ""),
            git_metadata_required=bool(record.get("git_metadata_required")),
            git_metadata_available=bool(record.get("git_metadata_available")),
        )
        if stored_fingerprint and stored_fingerprint != passport.fingerprint:
            raise ValueError("environment passport fingerprint mismatch")
        return passport


def build_environment_passport(
    candidate: WorkspaceSpec,
    *,
    candidate_id: str,
    snapshot_generation: str,
    verification_environment: Any = None,
    git_metadata_required: bool = False,
) -> EnvironmentPassport:
    profile = ProjectInspector().inspect(candidate.root)
    required = tuple(
        dict.fromkeys(
            tool
            for language in profile.languages
            for tool in _LANGUAGE_TOOLCHAINS.get(language, ())
        )
    )
    environment = ProjectEnvironmentFingerprint().describe(
        candidate,
        project_profile=profile,
        toolchain_names=required,
    )
    toolchains = dict(environment.get("toolchain") or {})
    missing_tools = tuple(
        tool
        for tool in required
        if tool not in toolchains or "unavailable" in str(toolchains[tool])
    )
    locks = {
        key: value
        for key, value in (environment.get("relevant_file_hashes") or {}).items()
        if key.lower().endswith((".lock", ".lock.json"))
        or Path(key).name.lower()
        in {"requirements.txt", "pyproject.toml", "package.json", "cargo.toml", "go.mod"}
    }
    dependency_environment: dict[str, Any] = {"status": "not_required"}
    if locks:
        identity = (
            verification_environment.identity()
            if hasattr(verification_environment, "identity")
            else {}
        )
        environment_root = identity.get("environment_root") or identity.get("python")
        available = bool(
            environment_root
            and Path(str(environment_root)).exists()
            and verification_environment is not None
        )
        dependency_environment = {
            "status": "available" if available else "unavailable",
            "environment_root": str(environment_root or ""),
            "readonly_mounts": list(identity.get("readonly_mounts") or ()),
        }
    available = not missing_tools and dependency_environment["status"] != "unavailable"
    git_metadata_available = Path(candidate.root, ".git").exists()
    remediation_parts = []
    if missing_tools:
        remediation_parts.append("prepare missing toolchains: " + ", ".join(missing_tools))
    if dependency_environment["status"] == "unavailable":
        remediation_parts.append("prepare the locked dependency environment")
    if git_metadata_required and not git_metadata_available:
        available = False
        remediation_parts.append("prepare candidate Git metadata")
    return EnvironmentPassport(
        candidate_id=candidate_id,
        snapshot_generation=snapshot_generation,
        execution_backend=candidate.execution_backend or "local",
        toolchains=toolchains,
        required_toolchains=required,
        dependency_locks=locks,
        dependency_environment=dependency_environment,
        git=dict(profile.git or {}),
        permitted_external_services=(),
        available=available,
        remediation="; ".join(remediation_parts),
        git_metadata_required=git_metadata_required,
        git_metadata_available=git_metadata_available,
    )


def environment_mounts(environment: Any) -> tuple[str, ...]:
    """Return existing secret-free read-only resource roots from authority."""
    if environment is None:
        return ()
    record = environment.to_record() if hasattr(environment, "to_record") else {}
    return tuple(
        str(path) for path in (record.get("readonly_mounts") or ()) if os.path.exists(path)
    )
