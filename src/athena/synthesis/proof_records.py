"""Proof-record projection for synthetic capabilities.

Split out of :class:`~athena.synthesis.proof_ledger.ProofLedger` at a real
ownership boundary: the ledger owns *observing* proofs as events arrive and
deciding when evidence is stale; this module owns the pure projection of a
capability's accumulated proof into its durable record shape.

Two things here are deliberately conservative rather than convenient:

* the signature lists are truncated to 64 entries and the fixture hashes are
  derived, so a proof record is bounded no matter how much the capability
  accumulates -- an unbounded proof record is a persistence problem waiting
  to happen;
* a savings metric that was never observed stays absent rather than becoming
  ``0``. Zero is a measurement; absence is not, and conflating them would let
  an unmeasured capability look like a worthless one.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from athena.synthesis.models import SyntheticCapability

__all__ = ["proof_record"]


def proof_record(cap: SyntheticCapability) -> dict:
    live_quality = cap.successes / cap.uses if cap.uses else 0.0
    validation_quality = (
        cap.validation.get("cases_passed", 0) / cap.validation.get("cases_total", 1)
        if cap.validation.get("cases_total")
        else 0.0
    )
    return {
        **dict(cap.validation),
        "oracle_receipts": [receipt.to_record() for receipt in cap.oracle_receipts],
        "lifecycle_state": cap.lifecycle_state,
        "quality_score": round(
            (validation_quality + live_quality) / (2 if cap.uses else 1),
            4,
        ),
        "last_used_at": cap.last_used_at,
        "fixture_count": len(cap.validation_cases or []),
        "fixture_hashes": [
            hashlib.sha256(
                json.dumps(case, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            for case in (cap.validation_cases or [])
        ],
        "required_capabilities": list(cap.required_capabilities),
        "supersedes": list(cap.supersedes),
        "evidence_dependencies": [
            dependency.to_record() for dependency in cap.evidence_dependencies
        ],
        "distinct_inputs": len(cap.input_signatures),
        "input_signatures": sorted(cap.input_signatures)[:64],
        "distinct_task_contexts": len(cap.task_context_signatures),
        "task_context_signatures": sorted(cap.task_context_signatures)[:64],
        "distinct_environments": len(cap.environment_fingerprints),
        "environment_fingerprints": sorted(cap.environment_fingerprints)[:64],
        "reuse_count": cap.reuse_count,
        "downstream_verifications": cap.downstream_verifications,
        "latency_saved_ms": round(cap.latency_saved_ms, 2),
        "turns_saved": cap.turns_saved,
        "accepted_requirements": cap.accepted_requirements,
        "failed_actions_avoided": cap.failed_actions_avoided,
        "necessary_capability_uses": cap.necessary_capability_uses,
        "benefit_observations": cap.benefit_observations[-64:],
        # Zero is not evidence that a savings metric was observed. Keep
        # the provenance explicit so promotion/ranking cannot mistake
        # unmeasured fields for a benchmark supplied by the caller.
        "reality_semantics": {
            # Host-derived binding persisted for restart rehydration; not
            # generated-source authority.
            "workspace_binding": (
                "project"
                if "WRITE_LOCAL" in cap.effective_effects or "DELETE" in cap.effective_effects
                else "process"
            ),
            "effective_effects": sorted(cap.effective_effects),
            "schema_version": 1,
        },
        "metric_provenance": {
            "reuse_count": "canonical_generated_invocation",
            "downstream_verifications": "canonical_passing_verification",
            "latency_saved_ms": ("service_measured" if cap.latency_saved_ms else "not_measured"),
            "turns_saved": "service_measured" if cap.turns_saved else "not_measured",
            "accepted_requirements": "canonical_verification_event",
            "failed_actions_avoided": "canonical_verification_event",
            "necessary_capability_uses": "canonical_verification_event",
        },
        "evidence_summary": {
            "execution_success": {
                "uses": cap.uses,
                "successes": cap.successes,
                "failures": cap.failures,
                "status": "verified" if cap.uses and cap.successes == cap.uses else "incomplete",
            },
            "contract_success": {
                "status": "verified"
                if cap.validation.get("all_passed") is True
                else "failed_or_unverified",
                "semantic_verification": dict(cap.validation.get("semantic_verification") or {}),
            },
            "downstream_task_verification": {
                "count": cap.downstream_verifications,
                "status": "verified" if cap.downstream_verifications else "unverified",
            },
            "reuse_on_new_inputs": {
                "count": cap.reuse_count,
                "distinct_inputs": len(cap.input_signatures),
                "status": "observed" if cap.reuse_count else "unobserved",
            },
            "observed_task_benefit": {
                "status": "verified" if cap.downstream_verifications else "unverified",
                "latency_saved_ms": round(cap.latency_saved_ms, 2),
                "turns_saved": cap.turns_saved,
                "accepted_requirements": cap.accepted_requirements,
                "failed_actions_avoided": cap.failed_actions_avoided,
                "necessary_capability_uses": cap.necessary_capability_uses,
                "observations": cap.benefit_observations[-64:],
            },
        },
        "validation_strength": cap.validation.get("tier", "unknown"),
        "family_id": cap.family_id,
        "revision": cap.revision,
        "parent_revision": cap.parent_revision,
        "active_revision": cap.active_revision,
        "superseded_by": cap.superseded_by,
        "usage": {
            "uses": cap.uses,
            "successes": cap.successes,
            "failures": cap.failures,
        },
    }
