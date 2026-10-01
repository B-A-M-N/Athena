"""Governed invariant-probe construction for Fusion experiments.

Invariant probes are declarative command specs executed through the canonical
capability dispatcher. This module owns translation and shadow-path rewriting;
the orchestrator owns when an experiment checks them and the Reality boundary
owns promotion.
"""

from __future__ import annotations

import os
from typing import Any

from athena.protocol.capabilities import CapabilityRequest, CapabilityRequestOrigin
from athena.protocol.tasks import VerificationType
from athena.protocol.continuations import SuspendedCall
from athena.protocol.ids import new_id

__all__ = ["InvariantProbeMechanism"]


class InvariantProbeMechanism:
    """Build and run declarative invariant probes under canonical dispatch."""

    def __init__(self, *, dispatcher: Any, world_state_store: Any) -> None:
        self._dispatcher = dispatcher
        self._world_state_store = world_state_store

    async def dispatch_probe(
        self,
        code: str,
        workspace: Any,
        profile: str | None,
        task_id: str | None = None,
    ) -> tuple[bool, str]:
        if self._dispatcher is None:
            raise RuntimeError("capability dispatcher is not bound to Fusion")
        request = CapabilityRequest(
            capability_id="execute",
            arguments={"language": "shell", "code": code},
            task_id=task_id,
            call_id=new_id("call"),
            origin=CapabilityRequestOrigin.TRUSTED_ORCHESTRATION,
        )
        result = await self._dispatcher.dispatch(request, workspace=workspace, profile=profile)
        if isinstance(result, SuspendedCall):
            return False, "probe requires approval; suspended"
        if isinstance(result, Exception):
            return False, str(result)
        ok = getattr(result.status, "value", str(result.status)) == "ok"
        detail = (getattr(result, "output", None) or "") + (getattr(result, "error", None) or "")
        return ok, detail

    def build(
        self,
        specs: list[dict] | None,
        *,
        branch: Any = None,
        profile: str | None = None,
        task_id: str | None = None,
    ):
        """Build an InvariantSet from canonical verification criteria.

        Canonical criteria use ``Criterion``/``VerificationSpec`` from
        ``athena.protocol.tasks``. Legacy ``{"command": ...}`` specs are
        accepted as a compatibility adapter and translated to canonical
        criteria before execution.
        """
        from athena.protocol.tasks import Criterion, VerificationSpec
        from athena.worldstate import InvariantSet

        invariant_set = InvariantSet(task_id=task_id, store=self._world_state_store)
        for spec in specs or []:
            probe = spec.get("probe")
            if probe is not None:
                raise ValueError(
                    "fusion invariants must use declarative verification specs; "
                    "arbitrary Python probes are not durable"
                )
            verification = spec.get("verification")
            if isinstance(verification, dict):
                verification = VerificationSpec(
                    type=VerificationType(str(verification.get("type") or "command")),
                    command=verification.get("command"),
                    path=verification.get("path"),
                    predicate=verification.get("predicate"),
                    capability=verification.get("capability"),
                )
            if verification is not None and isinstance(verification, VerificationSpec):
                criterion = Criterion(
                    id=str(spec.get("id") or spec.get("description") or ""),
                    description=str(spec.get("description") or ""),
                    verification=verification,
                    required=bool(spec.get("required", True)),
                )
            elif spec.get("command"):
                # Compatibility: translate the legacy command spec.
                verification = VerificationSpec(
                    type=VerificationType.COMMAND,
                    command=str(spec["command"]),
                )
                criterion = Criterion(
                    id=str(spec.get("id") or spec.get("description") or ""),
                    description=str(spec.get("description") or ""),
                    verification=verification,
                    required=bool(spec.get("required", True)),
                )
            else:
                raise ValueError(
                    f"invariant spec needs a canonical VerificationSpec "
                    f"or a legacy 'command': {spec!r}"
                )

            if (
                criterion.verification is not None
                and criterion.verification.type is VerificationType.COMMAND
                and branch is not None
            ):
                code = self.rewrite_to_shadow(
                    str(criterion.verification.command or ""), branch
                )

                async def command_probe(command=code):
                    ok, _ = await self.dispatch_probe(
                        command, branch.shadow_workspace, profile, task_id=task_id
                    )
                    return ok

                probe = command_probe
            elif criterion.verification is not None:
                probe = self._build_capability_probe(
                    criterion.verification, branch, profile, task_id
                )
            if probe is None:
                raise ValueError(f"invariant spec cannot be executed: {spec!r}")
            invariant_set.add(
                criterion.description,
                probe,
                definition=self._definition_for(criterion),
            )
        return invariant_set

    def _build_capability_probe(
        self,
        verification: Any,
        branch: Any | None,
        profile: str | None,
        task_id: str | None,
    ):
        """Build a probe from a non-command VerificationSpec via dispatch."""
        from athena.protocol.capabilities import CapabilityRequest
        from athena.protocol.capabilities import CapabilityRequestOrigin
        from athena.protocol.ids import new_id

        if verification.type is VerificationType.CAPABILITY_CHECK:
            cap_id = str(verification.capability or "")
            if not cap_id:
                raise ValueError("capability_check invariant requires a capability")

            async def capability_probe():
                request = CapabilityRequest(
                    capability_id=cap_id,
                    arguments={},
                    task_id=task_id,
                    call_id=new_id("call"),
                    origin=CapabilityRequestOrigin.TRUSTED_ORCHESTRATION,
                )
                result = await self._dispatcher.dispatch(
                    request,
                    workspace=branch.shadow_workspace if branch else None,
                    profile=profile,
                )
                ok = getattr(result.status, "value", str(result.status)) == "ok"
                return ok

            return capability_probe
        return None

    @staticmethod
    def _definition_for(criterion: Any) -> dict:
        """Return a serializable definition record for a canonical criterion."""
        v = criterion.verification
        if v is None:
            return {"type": "unspecified", "required": criterion.required}
        if v.type is VerificationType.COMMAND:
            return {"type": "command", "command": v.command, "required": criterion.required}
        return {
            "type": v.type.value,
            "required": criterion.required,
            "evidence_authority": getattr(v.evidence_authority, "value", str(v.evidence_authority)),
        }

    @staticmethod
    def rewrite_to_shadow(command: str, branch: Any) -> str:
        """Rewrite host paths to the shadow mount visible to sandbox execution."""
        real_root = os.path.realpath(branch.base_workspace.root)
        shadow_root = os.path.realpath(branch.shadow_workspace.root)
        if real_root == shadow_root:
            return command
        return command.replace(real_root, "/workspace")
