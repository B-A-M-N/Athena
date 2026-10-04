"""Restart reconciliation for persisted shadow branches.

Split out of ``ShadowEngine._load_branches`` at a real ownership boundary:
the engine owns live branch state; this module decides what a reloaded record
means after a restart.

Two invariants are enforced here, and both are fail-closed:

* **An unverifiable certificate is not a verified candidate.** If a branch
  claims a verification stage but its certificate no longer validates, the
  branch is demoted to ``RECOVERY_REQUIRED`` with ``STALE_CERTIFICATE``
  rather than resuming as if it were still verified.
* **A missing shadow workspace cannot be committed from.** An in-flight branch
  whose workspace vanished is likewise demoted, because its plan refers to
  files that no longer exist.

Neither case is silently repaired: the branch is retained for explicit
operator reconciliation.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "IN_FLIGHT_STATUSES",
    "STALE_CERTIFICATE",
    "reconcile_branch_record",
    "branch_from_record",
]

_logger = logging.getLogger("athena.shadow")

#: Commit state recorded when the certificate no longer validates.
STALE_CERTIFICATE = "STALE_CERTIFICATE"

#: Statuses that represent work that was in flight when the process stopped.
IN_FLIGHT_STATUSES = ("PROPOSED", "EXECUTING", "VERIFIED", "COMMITTING")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def reconcile_branch_record(record: dict, *, shadow_root: str) -> tuple[str, bool]:
    """Return the status a reloaded record must have, and whether it changed.

    Demotes a record that claims an in-flight or verified stage but can no
    longer justify it.  The record is mutated in place so the caller can
    persist the reconciliation.
    """
    from athena.verification.certificate import VerificationCertificate

    status = str(record.get("status") or "PROPOSED")
    certificate_record = dict(record.get("verification_certificate") or {})
    certificate = VerificationCertificate.from_record(certificate_record)
    if (
        certificate_record
        and not certificate.valid()
        and status
        in (
            *IN_FLIGHT_STATUSES,
            "COMMITTED",
        )
    ):
        record["error"] = (
            "verification certificate integrity check failed after restart; "
            "candidate requires reconciliation"
        )
        record["commit_state"] = STALE_CERTIFICATE
        return "RECOVERY_REQUIRED", True
    if status in IN_FLIGHT_STATUSES and not os.path.isdir(shadow_root):
        record["error"] = (
            "shadow workspace is missing after restart; "
            "commit outcome requires operator reconciliation"
        )
        return "RECOVERY_REQUIRED", True
    return status, False


def branch_from_record(
    record: dict,
    *,
    status: str,
    certificate: Any,
    branch_type,
    workspace_from_record,
    passport_type,
):
    """Build the live branch object for one reloaded record.

    ``branch_type``/``passport_type`` are injected so this module does not
    import the engine it feeds.  Raises ``KeyError``/``TypeError``/
    ``ValueError`` for a malformed record; the caller logs and skips it rather
    than losing the whole reload.
    """
    return branch_type(
        id=str(record["id"]),
        task_id=record.get("task_id"),
        base_workspace=workspace_from_record(record["base_workspace"]),
        shadow_workspace=workspace_from_record(record["shadow_workspace"]),
        proposal=[dict(item) for item in record.get("proposal") or ()],
        status=status,
        environment_passport=(
            passport_type.from_record(record["environment_passport"])
            if record.get("environment_passport")
            else None
        ),
        environment_remediation=str(record.get("environment_remediation") or ""),
        source_generation=str(record.get("source_generation") or ""),
        approval_continuation=(
            dict(record["approval_continuation"]) if record.get("approval_continuation") else None
        ),
        verification=[dict(item) for item in record.get("verification") or ()],
        verification_started_at=record.get("verification_started_at"),
        unsupported_resources=[
            dict(item)
            for item in record.get("unsupported_resources") or ()
            if isinstance(item, dict)
        ],
        verification_certificate=certificate,
        mutations=[dict(item) for item in record.get("mutations") or ()],
        base_manifest=dict(record.get("base_manifest") or {}),
        base_preimages=dict(record.get("base_preimages") or {}),
        error=record.get("error"),
        commit_plan=[dict(item) for item in record.get("commit_plan") or ()],
        commit_outcome=dict(record.get("commit_outcome") or {}),
        commit_state=str(record.get("commit_state") or "NOT_STARTED"),
        commit_started_at=record.get("commit_started_at"),
        commit_completed_at=record.get("commit_completed_at"),
        checkpoint_id=record.get("checkpoint_id"),
        policy_profile=record.get("policy_profile"),
        created_at=str(record.get("created_at") or _now()),
    )
