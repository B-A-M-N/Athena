"""Bounded extraction-proposal verification (audit item 15).

The model proposes {source_id, claim, exact span/location}; this module
verifies the proposal against the immutable source snapshot BEFORE any
evidence object is persisted. It never trusts the model's claim of
verification: admission is strictly verify-then-persist.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, Protocol

from athena.research.policy import SourcePolicyError, canonicalize_uri

__all__ = [
    "SpanVerificationPorts",
    "record_extraction_proposals",
    "verify_extraction_proposals",
]

_MAX_PROPOSALS = 50


class SpanVerificationPorts(Protocol):
    """The explicit capabilities span verification may observe.

    Span verification is verify-then-persist: it reads an immutable snapshot,
    checks the excerpt really occurs there, and only then writes evidence.
    Receiving these ports instead of the whole service keeps the service's
    store, artifact store, and verifier from becoming implicit authority.
    """

    async def get_source(self, source_id: str) -> Any: ...

    async def load_snapshot(self, artifact_uri: str) -> bytes: ...

    async def build_evidence_candidate(
        self, request: Any, args: dict[str, Any], context: Any, source: Any
    ) -> Any: ...

    async def verify_evidence(self, evidence: Any, source: Any) -> dict[str, Any]: ...

    async def save_evidence(self, evidence: Any) -> Any: ...


async def verify_extraction_proposals(
    ports: SpanVerificationPorts,
    request: Any,
    context: Any,
    proposals: list[Any],
    sources_by_uri: Mapping[str, Any],
) -> dict[str, Any]:
    """Verify model-proposed extraction spans against the immutable artifact.

    Each proposal is admitted only when the exact excerpt occurs in the
    task-visible, hash-verified snapshot. Returns evidence records and errors.
    """
    evidence_records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for index, raw in enumerate(proposals[:_MAX_PROPOSALS]):
        if not isinstance(raw, Mapping):
            errors.append({"index": index, "error": "proposal must be an object"})
            continue
        proposal = dict(raw)
        source_id = str(proposal.get("source_id") or "")
        if not source_id and proposal.get("uri"):
            try:
                source_id = str(sources_by_uri[canonicalize_uri(str(proposal["uri"]))]["id"])
            except (KeyError, SourcePolicyError):
                source_id = ""
        if not source_id:
            errors.append({"index": index, "error": "source_id or uri is required"})
            continue
        claim = str(proposal.get("claim") or "").strip()
        raw_span = proposal.get("span")
        span = dict(raw_span) if isinstance(raw_span, Mapping) else {}
        locator = dict(span.get("locator") or {})
        excerpt = str(span.get("text") or proposal.get("excerpt") or "")
        if not claim or not excerpt:
            errors.append({"index": index, "error": "claim and span text are required"})
            continue

        # Verify-before-persist boundary: the excerpt must exist in the
        # hash-verified immutable snapshot. The model may not assign
        # authority_class, verification status, or proof hashes.
        outcome = await _verify_and_record(
            ports,
            request,
            context,
            {
                "source_id": source_id,
                "claim": claim,
                "excerpt": excerpt,
                "locator": locator,
                "extraction_method": "proposed_span_verified",
                "metadata": {
                    "span_digest": hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
                    "proposal_source": "auxiliary_model",
                },
            },
        )
        if outcome.get("error"):
            errors.append({"index": index, "source_id": source_id, "error": outcome["error"]})
            continue
        record = outcome.get("evidence")
        if isinstance(record, Mapping):
            evidence_records.append(dict(record))
    return {"evidence_records": evidence_records, "errors": errors}


async def _verify_and_record(
    ports: SpanVerificationPorts, request: Any, context: Any, args: dict[str, Any]
) -> dict[str, Any]:
    """Verify the excerpt against the snapshot and persist only if verified."""
    source_id = str(args.get("source_id") or "")
    source = await ports.get_source(source_id)
    if source is None:
        return {"error": f"unknown source: {source_id}"}
    from athena.research.result_codec import source_visible as _source_visible

    if not _source_visible(source, request, context):
        return {"error": f"unknown source: {source_id}"}
    if not source.artifact_uri:
        return {"error": f"source {source_id} has no immutable snapshot"}

    # Verify artifact hash equals the recorded content hash.
    try:
        content = await ports.load_snapshot(source.artifact_uri)
    except (FileNotFoundError, OSError, ValueError) as exc:
        return {"error": f"source snapshot load failed: {exc}"}
    content_hash = hashlib.sha256(content).hexdigest()
    if source.content_hash and content_hash != source.content_hash:
        return {"error": f"source snapshot hash mismatch: expected {source.content_hash}"}
    excerpt = str(args.get("excerpt") or "")
    excerpt_bytes = excerpt.encode("utf-8")
    if excerpt_bytes not in content:
        return {"error": "proposed excerpt does not occur in the immutable source snapshot"}

    # Locator validation (best-effort: page/offset/line must match if present).
    locator = args.get("locator") or {}
    if isinstance(locator, Mapping) and locator:
        from athena.research.locator import validate_locator

        if not validate_locator(locator, content, excerpt):
            return {"error": "locator does not match the excerpt position in the snapshot"}

    # Construct the candidate and run canonical verification before persisting.
    evidence = await ports.build_evidence_candidate(request, args, context, source)
    if evidence is None:
        return {"error": "evidence candidate construction failed"}
    verification = await ports.verify_evidence(evidence, source)
    if verification.get("status") != "verified":
        return {
            "error": f"evidence verification failed: {verification.get('reason') or verification.get('status')}"
        }

    # Only now persist the evidence object.

    evidence.metadata.setdefault("verification_status", "verified")
    evidence.metadata.setdefault("content_hash", content_hash)
    await ports.save_evidence(evidence)
    return {"evidence": evidence.to_record()}


async def record_extraction_proposals(
    ports: SpanVerificationPorts,
    request,
    context,
    args,
    captures,
    sources_by_uri,
    evidence_records,
    evidence_errors,
) -> None:
    """Bounded extraction-proposal stage (audit item 15); Athena verifies spans."""
    extraction_proposals = args.get("extraction_proposals")
    if not isinstance(extraction_proposals, list) or not captures:
        return
    proposals_outcome = await verify_extraction_proposals(
        ports, request, context, extraction_proposals, sources_by_uri
    )
    evidence_records.extend(proposals_outcome.get("evidence_records", ()))
    evidence_errors.extend(proposals_outcome.get("errors", ()))
