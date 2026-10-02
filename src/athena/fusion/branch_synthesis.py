"""Branch-bound materialization for Fusion.

This mechanism receives a typed ``SynthesisFromBranchRequest`` carrying the
branch's exact evidence, not model-supplied code. It derives the lowest-
complexity materializable representation from the branch's proven call
sequence (workflow first, then generated capability only if needed), and
routes through the synthesis authority.
"""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from athena.workflows.models import Workflow, WorkflowStep


class MaterializationOutcomeKind(str, enum.Enum):
    """Typed synthesis materialization boundary (audit item 14)."""

    NOT_MATERIALIZABLE = "not_materializable"
    PERSISTENCE_FAILURE = "persistence_failure"
    VERIFICATION_FAILURE = "verification_failure"
    SYNTHESIS_BUG = "synthesis_bug"


@dataclass(frozen=True)
class MaterializationOutcome:
    """Typed distinction between unavailable and failed materialization.

    NOT_MATERIALIZABLE legitimately advances to the unavailable tier.
    Persistence/verification/synthesis failures are failures with
    diagnostics; callers must not silently rebrand them as unavailable.
    """

    kind: MaterializationOutcomeKind
    detail: str = ""


__all__ = ["BranchSynthesisMechanism"]


class BranchSynthesisMechanism:
    """Materialize a proven branch mechanism through the synthesis authority.

    Receives a typed request carrying branch evidence, derives the lowest-
    complexity representation (workflow first), and routes through the
    synthesis engine. The synthesis engine remains the sole creation
    authority when a generated capability is needed.
    """

    def __init__(
        self,
        *,
        shadow: Any,
        dispatcher: Any = None,
        fabric: Any = None,
        verification_environment: Any = None,
        verification_environment_resolver: Any = None,
        workflow_store: Any = None,
        synthesis: Any = None,
        synthesis_ref: Any = None,
    ) -> None:
        self._shadow = shadow
        self._dispatcher = dispatcher
        self._fabric = fabric
        self._verification_environment = verification_environment
        self._verification_environment_resolver = verification_environment_resolver
        self._workflow_store = workflow_store
        self._synthesis = synthesis
        self._synthesis_ref = synthesis_ref

    async def run(self, request: Any) -> dict[str, Any]:
        """Materialize a proven branch mechanism through the synthesis authority.

        The request carries the branch's exact mutation trace, verification
        receipts, and environment fingerprint. This mechanism derives the
        canonical materializable spec from that evidence and routes it to
        the synthesis engine, which remains the sole creation authority.
        """
        branch = self._shadow.get_branch(request.branch_id)
        self._validate_branch(branch, request.branch_id, request.task_id, None)
        effective_workspace = branch.shadow_workspace if branch else None
        branch_record = self._branch_record(branch, request.task_id)
        self._verify_trace_bundle(branch, request)

        environment = self._verification_environment
        resolver = self._verification_environment_resolver
        if environment is None and resolver is not None:
            try:
                environment = resolver(request.task_id)
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                raise ValueError(f"verification environment is unavailable: {exc}") from exc
        environment_record = environment.to_record() if environment is not None else None

        workspace_fingerprint = await self._workspace_fingerprint(
            effective_workspace, branch_record
        )
        if request.workspace_fingerprint and request.workspace_fingerprint != workspace_fingerprint:
            raise ValueError("branch workspace fingerprint changed since evidence capture")

        provenance = {
            "origin": "shadow_experiment",
            "branch_id": branch.id if branch is not None else None,
            "workspace_fingerprint": workspace_fingerprint,
            "verification_environment": environment_record,
            "mutation_trace": list(request.mutations),
            "verification_receipts": list(request.verification),
            "certificate": request.verification_certificate,
            "affected_resources": list(request.affected_resources),
        }

        # Tier 1: reuse an equivalent existing workflow when one exists.
        reused = await self._find_equivalent_workflow(branch, branch_record)
        if reused is not None:
            return {
                "workflow_id": reused.id,
                "workflow_name": reused.name,
                "admitted": True,
                "materialization_tier": "reuse",
                "branch_id": branch.id if branch is not None else None,
                "workspace_fingerprint": workspace_fingerprint,
                "verification_environment": environment_record,
                "provenance": provenance,
            }

        # Tier 2: create a deterministic workflow when the trace is
        # declaratively representable.
        spec = self._derive_workflow_from_evidence(branch, branch_record)
        if spec is not None:
            provenance["materialization_fingerprint"] = spec["materialization_fingerprint"]
            workflow = Workflow.create(
                name=spec["name"],
                description=spec["description"],
                steps=spec["steps"],
                provenance=provenance,
                task_scope=request.task_id,
            )
            admitted = False
            if self._workflow_store is not None:
                await self._workflow_store.save(workflow)
                admitted = True
            elif self._fabric is not None:
                surface = self._fabric
                if hasattr(surface, "save_workflow"):
                    surface.save_workflow(workflow)
                    admitted = True
                elif hasattr(surface, "register_workflow"):
                    surface.register_workflow(workflow)
                    admitted = True
            return {
                "workflow_id": workflow.id,
                "workflow_name": workflow.name,
                "admitted": admitted,
                "materialization_tier": "workflow",
                "branch_id": branch.id if branch is not None else None,
                "workspace_fingerprint": workspace_fingerprint,
                "verification_environment": environment_record,
                "provenance": provenance,
            }

        # Tier 3: invoke the canonical synthesis authority with the verified
        # trace to construct/validate a generated capability.
        if self._synthesis is not None:
            generated = await self._materialize_via_synthesis(request, provenance)
            if isinstance(generated, dict):
                return {
                    **generated,
                    "materialization_tier": "generated_capability",
                    "branch_id": branch.id if branch is not None else None,
                    "workspace_fingerprint": workspace_fingerprint,
                    "verification_environment": environment_record,
                    "provenance": provenance,
                }
            if (
                isinstance(generated, MaterializationOutcome)
                and generated.kind is not MaterializationOutcomeKind.NOT_MATERIALIZABLE
            ):
                return {
                    "admitted": False,
                    "materialization_tier": "failed",
                    "failure_kind": generated.kind.value,
                    "detail": generated.detail,
                    "branch_id": branch.id if branch is not None else None,
                    "workspace_fingerprint": workspace_fingerprint,
                    "verification_environment": environment_record,
                    "provenance": provenance,
                    "reason": "synthesis materialization failed",
                }

        # No tier succeeded: return a typed unavailable result rather than
        # pretending a fallback exists.
        return {
            "admitted": False,
            "materialization_tier": "unavailable",
            "branch_id": branch.id if branch is not None else None,
            "workspace_fingerprint": workspace_fingerprint,
            "verification_environment": environment_record,
            "provenance": provenance,
            "reason": "branch evidence does not contain a materializable mechanism",
        }

    def _verify_trace_bundle(self, branch: Any, request: Any) -> None:
        """Verify the trace bundle against the current branch before materializing.

        Do not trust a host-built request: a future caller can construct the
        typed port, so the bundle must still prove it matches the live branch.
        """
        from athena.protocol.fusion import TraceBundle

        trace = getattr(request, "trace", None)
        if trace is None:
            return  # legacy request without a bundle: the existing validation applies
        if not isinstance(trace, TraceBundle):
            raise ValueError("synthesis request trace is not a TraceBundle")
        if trace.branch_id != request.branch_id or trace.task_id != request.task_id:
            raise ValueError("trace bundle identity does not match the synthesis request")
        certificate_digest = str(
            (getattr(branch, "verification_certificate", None) or {}).get("certificate_hash")
            if hasattr(branch.verification_certificate, "get")
            else ""
        )
        if (
            trace.verification_certificate_digest
            and trace.verification_certificate_digest != certificate_digest
        ):
            raise ValueError("trace bundle certificate does not match the current branch")
        # Independently issued proof: the branch/certificate side must carry
        # the trace bundle digest it observed.  Comparing the request's own
        # record against its own digest is tautological and proves nothing.
        issued_digest = ""
        branch_record = getattr(branch, "to_record", None)
        branch_payload = branch_record() if callable(branch_record) else {}
        if isinstance(branch_payload, dict):
            issued_digest = str(branch_payload.get("trace_bundle_digest") or "")
        if not issued_digest and hasattr(branch, "trace_bundle_digest"):
            issued_digest = str(getattr(branch, "trace_bundle_digest") or "")
        if not issued_digest:
            raise ValueError(
                "trace bundle requires an independently issued digest from the branch side"
            )
        if issued_digest != trace.digest():
            raise ValueError("trace bundle digest does not match the branch-issued digest")

    async def _find_equivalent_workflow(
        self, branch: Any, branch_record: dict[str, Any] | None
    ) -> Any | None:
        """Tier 1: find an existing workflow that already materializes this mechanism."""
        store = self._workflow_store
        if store is None or branch is None:
            return None
        steps = [
            step
            for step in (getattr(branch, "proposal", None) or ())
            if isinstance(step, dict) and step.get("capability_id")
        ]
        if not steps:
            return None
        fingerprint = _workflow_fingerprint(steps)
        expected_name = "fusion_branch_" + fingerprint[:16]
        try:
            list_method = getattr(store, "list", None)
            if list_method is None:
                return None
            result = list_method()
            import inspect as _inspect

            if _inspect.isawaitable(result):
                result = await result
            for workflow in result or ():
                provenance = getattr(workflow, "provenance", None) or {}
                workflow_fingerprint = str(provenance.get("materialization_fingerprint") or "")
                if workflow_fingerprint == fingerprint:
                    return workflow
                if not workflow_fingerprint and getattr(workflow, "name", None) == expected_name:
                    return workflow
        except (OSError, RuntimeError, TypeError, ValueError):
            return None
        return None

    async def _materialize_via_synthesis(
        self, request: Any, provenance: dict[str, Any]
    ) -> dict[str, Any] | MaterializationOutcome:
        """Tier 3: ask the canonical synthesis authority to materialize."""
        synthesis = self._synthesis
        if synthesis is None:
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.NOT_MATERIALIZABLE,
                detail="synthesis authority is not configured",
            )
        trace = getattr(request, "trace", None)
        trace_record = trace.to_record() if trace is not None else {}
        try:
            result = synthesis(
                {
                    "operation": "generate",
                    "description": (
                        "Generated capability materialized from a verified shadow branch"
                    ),
                    "provenance": provenance,
                    "trace": trace_record,
                    "task_id": request.task_id,
                }
            )
            import inspect as _inspect

            if _inspect.isawaitable(result):
                result = await result
        except (OSError, RuntimeError) as exc:
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.PERSISTENCE_FAILURE,
                detail=str(exc),
            )
        except (TypeError, ValueError) as exc:
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.VERIFICATION_FAILURE,
                detail=str(exc),
            )
        except Exception as exc:  # noqa: BLE001 - synthesis boundary diagnostics
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.SYNTHESIS_BUG,
                detail=str(exc),
            )
        if not isinstance(result, dict):
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.SYNTHESIS_BUG,
                detail="synthesis returned a non-object result",
            )
        # The synthesis authority's own lifecycle/admission state is truth.
        # A capability id alone is not successful admission.
        lifecycle_state = str(result.get("lifecycle_state") or "").upper()
        validation_state = str(result.get("validation_state") or "").upper()
        admitted = bool(result.get("admitted"))
        failed = isinstance(result.get("failure"), Mapping) or bool(result.get("failed"))
        if failed or (
            lifecycle_state in {"FAILED", "REJECTED", "NOT_MATERIALIZABLE", "DEPRECATED"}
            or validation_state in {"FAILED", "REJECTED"}
        ):
            raw_failure = result.get("failure")
            failure = raw_failure if isinstance(raw_failure, Mapping) else {}
            detail = str(
                failure.get("detail")
                or failure.get("error")
                or result.get("error")
                or "synthesis explicitly rejected materialization"
            )
            kind = MaterializationOutcomeKind.NOT_MATERIALIZABLE
            if lifecycle_state in {"FAILED", "REJECTED"} or validation_state == "FAILED":
                kind = MaterializationOutcomeKind.VERIFICATION_FAILURE
            return MaterializationOutcome(kind=kind, detail=detail)
        if not admitted and lifecycle_state not in {"ACTIVE", "CANDIDATE", "DRAFT"}:
            return MaterializationOutcome(
                kind=MaterializationOutcomeKind.SYNTHESIS_BUG,
                detail=(
                    f"synthesis returned capability without admitted/lifecycle state: "
                    f"lifecycle={lifecycle_state!r}, validation={validation_state!r}"
                ),
            )
        return {
            "capability_id": str(result.get("capability_id") or ""),
            "admitted": admitted,
            "lifecycle_state": lifecycle_state or None,
            "validation_state": validation_state or None,
        }

    @staticmethod
    def _derive_workflow_from_evidence(
        branch: Any, branch_record: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Derive a declarative workflow spec from branch evidence.

        Materialization tries the lowest-complexity representation first:
        a deterministic workflow composed from the branch's proven call
        sequence. Returns None when the branch does not contain a proven
        mechanism that can be materialized declaratively.
        """
        if branch is None:
            return None
        proposal = getattr(branch, "proposal", None) or []
        verification = getattr(branch, "verification", None) or []
        if not proposal or not verification:
            return None

        steps = [
            dict(step) for step in proposal if isinstance(step, dict) and step.get("capability_id")
        ]
        if not steps:
            return None
        cap_ids = sorted({step["capability_id"] for step in steps})
        fingerprint = _workflow_fingerprint(steps)
        name = "fusion_branch_" + fingerprint[:16]
        description = (
            "Deterministic workflow materialized from a verified shadow "
            "branch. Composes: " + ", ".join(cap_ids)
        )
        workflow_steps = tuple(
            WorkflowStep(
                id=f"step_{i + 1}",
                capability_id=step["capability_id"],
                arguments={
                    **dict(step.get("arguments") or {}),
                    "__athena:materialization": {
                        "capability_revision": str(
                            step.get("capability_revision")
                            or step.get("revision")
                            or step.get("version")
                            or ""
                        ),
                        "contract_digest": str(step.get("contract_digest") or ""),
                    },
                },
            )
            for i, step in enumerate(steps)
        )
        return {
            "name": name,
            "description": description,
            "steps": workflow_steps,
            "materialization_fingerprint": fingerprint,
        }

    @staticmethod
    def _validate_branch(
        branch: Any, branch_id: str | None, task_id: str | None, workspace: Any | None
    ) -> None:
        if branch_id and (branch is None or branch.task_id != task_id):
            raise ValueError("synthesis branch is unavailable for this task")
        if branch is None:
            return
        effective_workspace = workspace or branch.shadow_workspace
        if effective_workspace is not branch.shadow_workspace:
            raise ValueError("synthesis workspace must be the selected branch workspace")
        if effective_workspace is None or not os.path.isdir(effective_workspace.root):
            raise ValueError("synthesis branch workspace is unavailable")
        if not branch.verification_certificate:
            raise ValueError("synthesis branch has no verification certificate")

    @staticmethod
    def _branch_record(branch: Any, task_id: str | None) -> dict[str, Any] | None:
        if branch is None:
            return None
        cert = branch.verification_certificate
        if hasattr(cert, "to_record"):
            record = cert.to_record()
        else:
            record = dict(cert) if isinstance(cert, dict) else {}
        if record.get("task_id") != task_id or record.get("branch_id") != branch.id:
            raise ValueError("synthesis branch proof identity does not match the selected branch")
        return record

    async def _workspace_fingerprint(
        self, workspace: Any | None, branch_record: dict[str, Any] | None
    ) -> str | None:
        if workspace is None:
            return None
        fingerprint = await self._shadow.workspace_fingerprint(workspace.root)
        if branch_record and branch_record.get("candidate_fingerprint"):
            if fingerprint != branch_record["candidate_fingerprint"]:
                raise ValueError("synthesis branch workspace fingerprint changed before validation")
        return fingerprint


def _workflow_fingerprint(steps: list[dict]) -> str:
    """Canonical fingerprint over ordered mechanism identity components.

    Capability revision/version and relevant contract/schema digests are part
    of the mechanism: ``foo@v1`` and ``foo@v2`` are not equivalent even when
    their arguments are identical.
    """
    import hashlib
    import json as _json

    payload = []
    for step in steps:
        descriptor = step.get("descriptor")
        contract_digest = str(step.get("contract_digest") or "") or str(
            (descriptor or {}).get("contract_digest") or ""
        )
        payload.append(
            {
                "capability_id": str(step.get("capability_id") or ""),
                "capability_revision": str(
                    step.get("capability_revision")
                    or step.get("revision")
                    or step.get("version")
                    or ""
                ),
                "contract_digest": contract_digest,
                "arguments": step.get("arguments") or {},
            }
        )
    encoded = _json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
