"""Trusted observation verification for durable outcome claims.

Owns the PENDING_OBSERVATION -> VERIFIED promotion transaction (extracted
from :mod:`athena.worldstate.store`, which owns claim CRUD). Evidence is
validated and persisted atomically with the status transition.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from athena.worldstate.dependency_relation import decode_claim_dependencies

__all__ = ["verify_outcome_claim"]


def _now() -> str:
    return datetime.now(UTC).isoformat()

async def verify_outcome_claim(
    db: object,
    claim_id: str,
    *,
    observation: dict,
    expected_dependency_revisions: dict[str, str] | None = None,
) -> str:
    """Promote a PENDING_OBSERVATION claim to VERIFIED on trusted observation.

    The observation is trusted evidence, not caller decoration. Reject
    empty/falsy observations and failed observations at the store boundary so
    a caller cannot promote a claim without real evidence. Evidence is
    persisted atomically with the status transition.
    """
    if not observation or not observation.get("ok"):
        raise ValueError(f"outcome observation for {claim_id} is invalid: must be a non-empty dict with ok=True")
    observed_at = str(observation.get("observed_at") or _now())
    provenance = str(observation.get("observer") or "athena-service")
    evidence_payload = json.dumps({"observation": dict(observation), "observed_at": observed_at, "observer": provenance})
    async with db.transaction(mode="IMMEDIATE"):
        row = await db.fetch_one("SELECT status, depends_on_paths, text FROM claims WHERE id = ?", (claim_id,))
        if row is None:
            raise ValueError(f"outcome claim not found: {claim_id}")
        if row["status"] != "PENDING_OBSERVATION":
            raise ValueError(
                f"outcome claim {claim_id} is {row['status']!r}; "
                "only PENDING_OBSERVATION may be promoted"
            )
        # P0-review: a mismatched predicate is not valid evidence.
        claim_predicate = str(row["text"] or "")
        observed_predicate = str(observation.get("predicate") or "")
        if claim_predicate and observed_predicate != claim_predicate:
            raise ValueError(
                f"outcome observation for {claim_id} certifies predicate "
                f"{observed_predicate!r}, not the claim predicate {claim_predicate!r}"
            )
        refs = decode_claim_dependencies({"depends_on": json.loads(row["depends_on_paths"] or "[]")})
        _verify_dependency_revisions(claim_id, expected_dependency_revisions, refs)
        await db.execute_raw(
            "UPDATE claims SET status = 'VERIFIED', evidence = ? WHERE id = ?", (evidence_payload, claim_id)
        )
        await db.execute_raw(
            "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
            (claim_id, json.dumps({"promoted_by": provenance, "observed_at": observed_at}), _now()),
        )
    return "VERIFIED"


def _verify_dependency_revisions(claim_id, expected_dependency_revisions, refs) -> None:
    """A pinned dependency revision that moved makes the observation obsolete."""
    for ref in refs or ():
        expected_rev = (expected_dependency_revisions or {}).get(ref.reference)
        if expected_rev is not None and ref.revision is not None and ref.revision != expected_rev:
            raise ValueError(
                f"dependency {ref.reference} revision {ref.revision!r} does not match "
                f"expected {expected_rev!r}; observation is obsolete"
            )
