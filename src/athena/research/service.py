"""Durable research/evidence capability.

This capability deliberately stops at the epistemic boundary.  It records
source snapshots, evidence, claim links, and research gaps, and can verify an
excerpt against a captured artifact.  Network acquisition is a single named,
policy-controlled primitive (`research.acquisition.fetch_pinned`): DNS-pinned,
redirect-free, and bounded.  No other path in this module fetches URLs.
"""

from __future__ import annotations
import hashlib
import json
import socket
from collections.abc import Mapping
from typing import Any, Sequence
from urllib.parse import urlsplit

from athena.protocol.artifacts import parse_artifact_uri
from athena.research.commands import ResearchCommand
from athena.protocol.capabilities import (
    CapabilityFailure,
    CapabilityFailureCode,
    CapabilityRequest,
    CapabilityResult,
)
from athena.research.models import (
    EvidenceObject,
    ResearchGap,
    SourceRecord,
)
from athena.research.acquisition import (
    fetch_pinned,
    SourceAcquisitionError,
)
from athena.research.discovery import (
    BraveSearchProvider,
    HttpDiscoveryProvider,
    ResearchDiscoveryProvider,
    TavilySearchProvider,
)
from athena.research.span_verification import SpanVerificationPorts
from athena.research.policy import (
    SourcePolicy,
    classify_source,
)
from athena.research.assessment import (
    assess_evidence,
    bundle_evidence,
    critique_evidence,
)
from athena.research.domain_dispatch import RunCommandMixin
from athena.research.planning import plan_research
from athena.research.result_codec import (
    artifact_visible as _artifact_visible,
    evidence_visible as _evidence_visible,
    index_snapshot as _index_snapshot,
    json_text as _json,
    result as _result,
    source_visible as _source_visible,
)
from athena.research.verification import verify_evidence


class ResearchService(RunCommandMixin):
    """Coordinate discovery, durable evidence, policy, and verification."""

    def __init__(
        self,
        store,
        *,
        artifact_store=None,
        source_policy: SourcePolicy | None = None,
        host_resolver=None,
        discovery_provider=None,
        discovery_providers: Sequence[ResearchDiscoveryProvider | Any] | None = None,
    ) -> None:
        self._store = store
        self._artifacts = artifact_store
        self._source_policy = source_policy or SourcePolicy()
        self._host_resolver = host_resolver or socket.getaddrinfo
        configured = tuple(discovery_providers or ())
        if discovery_provider is not None and discovery_provider not in configured:
            configured = (*configured, discovery_provider)
        self._discovery_providers = configured

    def span_verification_ports(self) -> SpanVerificationPorts:
        """The explicit capabilities bounded span verification may observe.

        Span verification must read an immutable snapshot, verify the excerpt,
        and persist only afterwards.  Handing it these ports — rather than the
        service — keeps the store, artifact store, and verifier from becoming
        implicit authority inside that mechanism.
        """
        return _SpanPorts(
            store=self._store,
            artifacts=self._artifacts,
            build_candidate=self.build_evidence_candidate,
            verify=self._verify_evidence,
        )

    def _conformance_failure_probe(self) -> dict:
        failure = CapabilityFailure(
            code=CapabilityFailureCode.DOMAIN_REJECTED,
            detail="conformance probe",
            stage="invoke",
        )
        return failure.to_metadata()

    async def execute(self, request: CapabilityRequest, **kw) -> CapabilityResult:
        """Capability adapter: translate one request around ``run_command()``."""

        args = dict(request.arguments or {})
        context = kw.get("context")
        project_id = getattr(getattr(context, "workspace", None), "id", None)
        command = ResearchCommand(
            operation=str(args.get("operation") or ""),
            arguments=args,
            task_id=request.task_id,
            session_id=request.session_id,
            call_id=request.call_id,
            project_id=project_id,
        )
        domain = await self.run_command(command)
        if not domain.ok:
            return CapabilityResult.failure(
                request,
                CapabilityFailure(
                    code=CapabilityFailureCode.DOMAIN_REJECTED,
                    detail=domain.error or "research command failed",
                    stage="invoke",
                ),
            )
        payload = dict(domain.payload)
        raw_output = payload.pop("_raw_output", None)
        if raw_output is None:
            raw_output = json.dumps(payload)
        return _result(request, output=str(raw_output))

    async def invoke(self, request: CapabilityRequest, **kw) -> CapabilityResult:
        """Compatibility entry point for direct domain-service callers."""
        return await self.execute(request, **kw)

    async def _discover(self, request, args, context) -> CapabilityResult:
        """Compose bounded discovery through its extracted collaborator."""
        from athena.research.discovery_candidates import discover_candidates

        return await discover_candidates(self, request, args, context)

    async def _fetch(self, request, args, context) -> CapabilityResult:
        """Fetch one allowlisted source and persist its immutable snapshot.

        This is intentionally a small acquisition primitive, not a crawler.
        Redirects are not followed: a redirect target is a new URL that must
        pass SourcePolicy independently. Response bodies are bounded before
        artifact persistence so an external source cannot exhaust task state.
        """
        if not request.task_id:
            return _result(request, ok=False, error="fetch requires a task")
        canonical = self._source_policy.check(str(args.get("uri") or ""))
        if canonical.startswith("artifact://"):
            return _result(
                request,
                ok=False,
                error="fetch accepts http/https; use record_source for artifacts",
            )
        network_policy = getattr(getattr(context, "workspace", None), "network_policy", None)
        if getattr(network_policy, "value", network_policy) == "deny":
            return _result(request, ok=False, error="network denied by workspace policy")
        if self._artifacts is None:
            return _result(request, ok=False, error="artifact store not available")

        parsed = urlsplit(canonical)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        timeout = min(float(args.get("timeout") or 15.0), 30.0)
        max_bytes = min(int(args.get("max_bytes") or 2_000_000), 10_000_000)
        try:
            acquired = await fetch_pinned(
                source_policy=self._source_policy,
                host_resolver=self._host_resolver,
                canonical=canonical,
                host=host,
                port=port,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except SourceAcquisitionError as exc:
            return _result(request, ok=False, error=str(exc))

        content = acquired.content
        media_type = acquired.media_type
        status_code = acquired.status_code
        resolved_addresses = acquired.resolved_addresses
        ref = await self._artifacts.save(
            task_id=request.task_id,
            content=content,
            mime_type=media_type,
            producer="research.fetch",
            metadata={"source_uri": canonical, "status_code": status_code},
        )
        source = SourceRecord.for_uri(
            canonical,
            title=str(args.get("title") or ""),
            source_type=str(args.get("source_type") or "web"),
            authority_class=classify_source(canonical),
            content_hash=hashlib.sha256(content).hexdigest(),
            artifact_uri=ref.uri,
            published_at=args.get("published_at"),
            task_id=request.task_id,
            project_id=getattr(getattr(context, "workspace", None), "id", None),
            metadata={
                **dict(args.get("metadata") or {}),
                "status_code": status_code,
                "mime_type": media_type,
                "bytes": len(content),
                "resolved_addresses": list(resolved_addresses),
            },
        )
        await self._store.save_source(source)
        await _index_snapshot(self._store, source, content, mime_type=media_type)
        return _result(
            request,
            output=_json({"source": source.to_record()}),
            metadata={
                "status_code": status_code,
                "bytes": len(content),
                "resolved_addresses": list(resolved_addresses),
            },
        )

    async def _record_source(self, request, args, context) -> CapabilityResult:
        if not request.task_id:
            return _result(request, ok=False, error="record_source requires a task")
        canonical = self._source_policy.check(str(args.get("uri") or ""))
        content = args.get("content")
        artifact_uri = args.get("artifact_uri")
        content_hash = None
        snapshot: bytes | str | None = None
        if content is not None and artifact_uri is not None:
            return _result(
                request,
                ok=False,
                error="provide source content or artifact_uri, not both",
            )
        if content is not None:
            if self._artifacts is None:
                return _result(request, ok=False, error="artifact store not available")
            data = str(content).encode("utf-8")
            snapshot = data
            content_hash = hashlib.sha256(data).hexdigest()
            ref = await self._artifacts.save(
                task_id=request.task_id,
                content=data,
                mime_type="text/plain",
                producer="research.source",
                metadata={"source_uri": canonical},
            )
            artifact_uri = ref.uri
        elif artifact_uri is not None:
            if self._artifacts is None:
                return _result(request, ok=False, error="artifact store not available")
            if parse_artifact_uri(str(artifact_uri)) is None:
                return _result(request, ok=False, error="artifact_uri is not an artifact URI")
            if not await _artifact_visible(self._artifacts, str(artifact_uri), request.task_id):
                return _result(
                    request, ok=False, error="artifact snapshot is not visible to this task"
                )
            loaded_snapshot = await self._artifacts.load(str(artifact_uri))
            if not isinstance(loaded_snapshot, bytes):
                return _result(request, ok=False, error="artifact snapshot is not bytes")
            snapshot = loaded_snapshot
            content_hash = hashlib.sha256(loaded_snapshot).hexdigest()
        source = SourceRecord.for_uri(
            canonical,
            title=str(args.get("title") or ""),
            source_type=str(args.get("source_type") or "web"),
            authority_class=classify_source(canonical),
            content_hash=content_hash,
            artifact_uri=artifact_uri,
            published_at=args.get("published_at"),
            task_id=request.task_id,
            project_id=getattr(getattr(context, "workspace", None), "id", None),
            metadata=args.get("metadata") or {},
        )
        await self._store.save_source(source)
        await _index_snapshot(
            self._store,
            source,
            snapshot,
            mime_type=str((args.get("metadata") or {}).get("mime_type") or "text/plain"),
        )
        return _result(request, output=_json({"source": source.to_record()}))

    async def _sources(self, request, args, context) -> CapabilityResult:
        workspace = getattr(context, "workspace", None)
        sources = await self._store.list_sources(
            task_id=request.task_id,
            project_id=getattr(workspace, "id", None),
            query=args.get("query"),
            limit=int(args.get("limit") or 50),
        )
        return _result(request, output=_json({"sources": [s.to_record() for s in sources]}))

    async def _search(self, request, args, context) -> CapabilityResult:
        """Search captured local records without acquiring new network data."""
        query = str(args.get("query") or "").strip()
        if not query:
            return _result(request, ok=False, error="search requires query")
        workspace_id = getattr(getattr(context, "workspace", None), "id", None)
        sources = await self._store.list_sources(
            task_id=request.task_id,
            project_id=workspace_id,
            query=query,
            limit=int(args.get("limit") or 50),
        )
        evidence = await self._store.list_evidence(
            task_id=request.task_id,
            project_id=workspace_id,
            query=query,
            limit=int(args.get("limit") or 50),
        )
        content_hits = await self._search_content(
            query,
            task_id=request.task_id,
            project_id=workspace_id,
            limit=int(args.get("limit") or 50),
        )
        return _result(
            request,
            output=_json(
                {
                    "query": query,
                    "sources": [source.to_record() for source in sources],
                    "evidence": [item.to_record() for item in evidence],
                    "content_hits": content_hits,
                }
            ),
        )

    async def _search_content(
        self,
        query: str,
        *,
        task_id: str | None,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        search = getattr(self._store, "search_content", None)
        if search is None:
            return []
        return await search(
            query,
            task_id=task_id,
            project_id=project_id,
            limit=limit,
        )

    async def _record_evidence(self, request, args, context) -> CapabilityResult:
        if not request.task_id:
            return _result(request, ok=False, error="record_evidence requires a task")
        source_id = str(args.get("source_id") or "")
        source = await self._store.get_source(source_id)
        if source is None:
            return _result(request, ok=False, error=f"unknown source: {source_id}")
        # Source IDs are not bearer tokens. A task may cite its own capture or
        # a source explicitly promoted to its project, but not another task's
        # private source. Apply the same rule to relation targets below.
        if not _source_visible(source, request, context):
            return _result(request, ok=False, error=f"unknown source: {source_id}")
        related_ids = tuple(args.get("corroborates") or ()) + tuple(args.get("contradicts") or ())
        for related_id in related_ids:
            related = await self._store.get_evidence(str(related_id))
            if related is None or not await _evidence_visible(
                related, request, context, self._store.get_source
            ):
                return _result(
                    request,
                    ok=False,
                    error=f"related evidence is not visible: {related_id}",
                )
        receipt = args.get("receipt")
        if receipt is not None and not isinstance(receipt, Mapping):
            return _result(request, ok=False, error="receipt must be an object")
        evidence = self.build_evidence_candidate_sync(request, args, source)
        if evidence is None:
            return _result(request, ok=False, error="evidence candidate construction failed")
        await self._store.save_evidence(evidence)
        return _result(request, output=_json({"evidence": evidence.to_record()}))

    def build_evidence_candidate_sync(
        self, request, args: Mapping[str, Any], source: SourceRecord
    ) -> EvidenceObject | None:
        """Build an evidence candidate from request args and a loaded source.

        The model may propose the excerpt, but the immutable source snapshot
        remains the authority. This method does not persist or verify; it
        constructs the candidate so callers can run canonical verification
        before admission.
        """
        if not request.task_id:
            return None
        metadata = dict(args.get("metadata") or {})
        receipt = args.get("receipt")
        if receipt is not None:
            metadata["receipt"] = dict(receipt)
        excerpt = str(args.get("excerpt") or "")
        metadata.setdefault("source_content_hash", source.content_hash)
        metadata.setdefault("excerpt_hash", hashlib.sha256(excerpt.encode("utf-8")).hexdigest())
        metadata.setdefault("normalization_version", "1")
        return EvidenceObject.for_content(
            source_id=str(args.get("source_id") or ""),
            extracted_claim=str(args.get("claim") or ""),
            exact_supporting_excerpt=excerpt,
            locator=args.get("locator") or {},
            evidence_type=str(args.get("evidence_type") or "quote"),
            authority_class=source.authority_class,
            extraction_method=str(args.get("extraction_method") or "model"),
            extraction_model=args.get("extraction_model"),
            confidence=args.get("confidence"),
            task_id=request.task_id,
            claim_id=args.get("claim_id"),
            corroborates=tuple(args.get("corroborates") or ()),
            contradicts=tuple(args.get("contradicts") or ()),
            source_revision=source.revision,
            source_content_hash=source.content_hash,
            acquired_at=source.retrieved_at,
            confidence_calibration=args.get("confidence_calibration") or {},
            metadata=metadata,
        )

    async def build_evidence_candidate(
        self, request, args: Mapping[str, Any], context, source: SourceRecord
    ) -> EvidenceObject | None:
        """Async candidate construction for the verify-before-persist boundary."""
        return self.build_evidence_candidate_sync(request, args, source)

    async def _evidence(self, request, args, context) -> CapabilityResult:
        records = await self._store.list_evidence(
            task_id=request.task_id,
            project_id=getattr(getattr(context, "workspace", None), "id", None),
            source_id=args.get("source_id"),
            claim_id=args.get("claim_id"),
            query=args.get("query"),
            limit=int(args.get("limit") or 50),
        )
        return _result(request, output=_json({"evidence": [e.to_record() for e in records]}))

    async def _record_gap(self, request, args) -> CapabilityResult:
        if not request.task_id:
            return _result(request, ok=False, error="record_gap requires a task")
        gap = ResearchGap.create(
            str(args.get("objective") or ""),
            str(args.get("question") or ""),
            kind=str(args.get("kind") or "unsupported_claim"),
            required=bool(args.get("required", True)),
            task_id=request.task_id,
            metadata=args.get("metadata") or {},
        )
        await self._store.save_gap(gap)
        return _result(request, output=_json({"gap": gap.to_record()}))

    async def _gaps(self, request, args) -> CapabilityResult:
        gaps = await self._store.list_gaps(
            task_id=request.task_id,
            status=args.get("status"),
            limit=int(args.get("limit") or 100),
        )
        return _result(request, output=_json({"gaps": [g.to_record() for g in gaps]}))

    async def _close_gap(self, request, args, context) -> CapabilityResult:
        if not request.task_id:
            return _result(request, ok=False, error="close_gap requires a task")
        gap_id = str(args.get("gap_id") or "")
        if not gap_id:
            return _result(request, ok=False, error="close_gap requires gap_id")
        for evidence_id in tuple(args.get("evidence_ids") or ()):
            evidence = await self._store.get_evidence(str(evidence_id))
            if evidence is None or not await _evidence_visible(
                evidence, request, context, self._store.get_source
            ):
                return _result(
                    request,
                    ok=False,
                    error=f"evidence is not visible: {evidence_id}",
                )
        gap = await self._store.close_gap(
            gap_id, evidence_ids=tuple(args.get("evidence_ids") or ()), task_id=request.task_id
        )
        if gap is None:
            return _result(request, ok=False, error=f"unknown gap: {gap_id}")
        return _result(request, output=_json({"gap": gap.to_record()}))

    async def _verify(self, request, args, context) -> CapabilityResult:
        if not request.task_id:
            return _result(request, ok=False, error="verify requires a task")
        evidence_id = str(args.get("evidence_id") or "")
        evidence = await self._store.get_evidence(evidence_id)
        if evidence is None:
            return _result(request, ok=False, error=f"unknown evidence: {evidence_id}")
        source = await self._store.get_source(evidence.source_id)
        if source is None:
            return _result(request, output=_json({"status": "invalid", "reason": "source missing"}))
        if not _source_visible(source, request, context) or not await _evidence_visible(
            evidence, request, context, self._store.get_source
        ):
            return _result(request, ok=False, error=f"unknown evidence: {evidence_id}")
        verification = await self._verify_evidence(evidence, source)
        return _result(
            request,
            output=_json(
                {
                    **verification,
                    "evidence_id": evidence.id,
                    "source_id": source.id,
                }
            ),
        )

    async def _plan(self, request, args, context) -> CapabilityResult:
        """Persist a bounded research plan and retrieve local candidates.

        Planning is intentionally deterministic: it creates durable gaps and
        searches only already captured snapshots, leaving acquisition to the
        separate policy-controlled ``fetch`` route.
        """
        return await plan_research(
            request,
            args,
            context,
            store=self._store,
            search_content=self._search_content,
        )

    async def _assess(self, request, args, context) -> CapabilityResult:
        """Delegate to the assessment owner."""
        return await assess_evidence(
            request,
            args,
            context,
            store=self._store,
            verify_evidence=self._verify_evidence,
        )

    async def _critique(self, request, args, context) -> CapabilityResult:
        """Delegate to the assessment owner."""
        return await critique_evidence(
            request,
            args,
            context,
            store=self._store,
            verify_evidence=self._verify_evidence,
        )

    async def _bundle(self, request, args, context) -> CapabilityResult:
        """Delegate to the assessment owner."""
        return await bundle_evidence(
            request,
            args,
            context,
            store=self._store,
            verify_evidence=self._verify_evidence,
        )

    def workflow_ports(self):
        """Compose the explicit research workflow port set."""
        from athena.research.workflow import ResearchWorkflowPorts

        return ResearchWorkflowPorts(
            store=self._store,
            discover=self._discover,
            fetch=self._fetch,
            plan=self._plan,
            record_source=self._record_source,
            record_evidence=self._record_evidence,
            search=self._search,
            assess=self._assess,
            bundle=self._bundle,
            span_verification=self.span_verification_ports(),
        )

    async def _autonomous_acquire(
        self,
        request,
        context,
        requirements: Sequence[Mapping[str, Any]],
        args: Mapping[str, Any],
    ):
        from athena.research.workflow import autonomous_acquire

        return await autonomous_acquire(
            self.workflow_ports(), request, context, requirements, args
        )

    async def _run(self, request, args, context) -> CapabilityResult:
        """Run one bounded, explicit research workflow through its owner."""
        from athena.research.workflow import run_bounded_research

        return await run_bounded_research(self.workflow_ports(), request, args, context)

    async def _verify_evidence(
        self,
        evidence: EvidenceObject,
        source: SourceRecord | None,
    ) -> dict[str, Any]:
        return await verify_evidence(evidence, source, self._artifacts)


__all__ = [
    "BraveSearchProvider",
    "HttpDiscoveryProvider",
    "ResearchDiscoveryProvider",
    "ResearchService",
    "TavilySearchProvider",
]


class _SpanPorts:
    """Adapter exposing only the span-verification capability surface."""

    __slots__ = ("_artifacts", "_build", "_store", "_verify")

    def __init__(self, *, store, artifacts, build_candidate, verify) -> None:
        self._store = store
        self._artifacts = artifacts
        self._build = build_candidate
        self._verify = verify

    async def get_source(self, source_id: str):
        return await self._store.get_source(source_id)

    async def load_snapshot(self, artifact_uri: str) -> bytes:
        if self._artifacts is None:
            raise RuntimeError("research artifact store is not configured")
        return await self._artifacts.load(artifact_uri)

    async def build_evidence_candidate(self, request, args, context, source):
        return await self._build(request, args, context, source)

    async def verify_evidence(self, evidence, source):
        return await self._verify(evidence, source)

    async def save_evidence(self, evidence):
        return await self._store.save_evidence(evidence)
