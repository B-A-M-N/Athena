"""The typed work-evidence record.

Split out of :mod:`athena.evidence` at a real ownership boundary: the record
is the shared vocabulary between the canonical dispatcher-receipt path and the
legacy name-inference fallback, so it cannot live in either one.

``resources`` is the canonical resource identity a call actually touched, and
only the dispatcher receipt may populate it. The legacy path always reports an
empty tuple -- that restriction is why a weaker inference cannot be mistaken
for real resource proof.

``causal_ref`` covers executed work that was not itself a workspace mutation,
such as a spawned process, so such work is still traceable.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["WorkEvidence"]


@dataclass(frozen=True)
class WorkEvidence:
    """Typed proof that a capability crossed the requested work boundary."""

    kind: str
    capability_id: str
    operation: str = ""
    call_id: str = ""
    mutation_ref: str | None = None
    # Neutral causal receipt for executed work that was not itself a
    # workspace mutation (for example, an executed process or command).
    causal_ref: str | None = None
    artifact_ref: str | None = None
    external_receipt: str | None = None
    research_ready: bool = False
    research_bundle_id: str | None = None
    research_requirement_ids: tuple[str, ...] = ()
    research_evidence_ids: tuple[str, ...] = ()
    research_gap_ids: tuple[str, ...] = ()
    # Canonical resource identities actually touched by the call.
    resources: tuple[str, ...] = ()
