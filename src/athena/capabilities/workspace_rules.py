"""Workspace rule resolution for contained execution.

Split out of :mod:`athena.capabilities.execute` at a real ownership boundary:
the capability owns running code; this module owns translating a workspace's
declared path rules into host mount paths that are actually contained.

Containment is the whole job here, and it is enforced by construction rather
than by later validation:

* each rule path is resolved to its real path -- symlinks included -- and kept
  only if it is the workspace root itself or genuinely beneath it. A rule that
  escapes the workspace is **dropped**, not clamped, because a rule pointing
  outside the workspace cannot be honored safely;
* the allow/deny distinction is carried through exactly, so a deny rule never
  contributes to the writable set and an allow rule never contributes to the
  read-only set;
* results are de-duplicated while preserving declaration order.

`trusted_toolchain_paths` lives here for the same reason: choosing which
read-only tools a routed workspace may use is a containment decision. It never
falls back to an arbitrary `HOME`; only an explicitly sandboxed or verification
backend is granted toolchain paths at all.
"""

from __future__ import annotations

import os
import shutil

__all__ = [
    "candidate_python_environment",
    "canonical_workspace_rules",
    "trusted_toolchain_paths",
]


def canonical_workspace_rules(ws, root: str, *, allow: bool) -> tuple[str, ...]:
    """Convert workspace-relative rules to contained host mount paths."""
    paths: list[str] = []
    for rule in tuple(getattr(ws, "writable", ()) or ()):
        if bool(rule.allow) is not allow:
            continue
        raw = os.fspath(rule.path)
        candidate = os.path.realpath(
            os.path.abspath(raw if os.path.isabs(raw) else os.path.join(root, raw))
        )
        if candidate == root or candidate.startswith(root + os.sep):
            if candidate not in paths:
                paths.append(candidate)
    return tuple(paths)


def candidate_python_environment(workspace_root: str) -> dict[str, str]:
    """Return the minimal project import environment for a routed workspace."""
    source_root = os.path.join(workspace_root, "src")
    env = {"PYTHONDONTWRITEBYTECODE": "1"}
    if os.path.isdir(source_root):
        env["PYTHONPATH"] = source_root
    return env


def trusted_toolchain_paths(workspace) -> tuple[str, ...]:
    """Select exact read-only verification tools, never an arbitrary HOME."""
    backend = getattr(workspace, "execution_backend", None) or "local"
    if backend not in {"shadow", "verification", "sandbox"}:
        return ()
    paths: list[str] = []
    uv = shutil.which("uv")
    if uv:
        paths.append(os.path.realpath(uv))
    return tuple(dict.fromkeys(paths))
