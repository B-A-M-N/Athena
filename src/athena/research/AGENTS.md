# Research

## Purpose

Acquire, store, filter, and verify evidence under explicit source policy.

## Contract

Research preserves source identity, provenance, freshness, and verification
state. It does not decide task completion or silently promote evidence.

Mechanisms receive explicit ports, not the service. Bounded span
verification in particular must never reach through a service reference for
the store, artifact store, or verifier; `ResearchService.span_verification_ports()`
composes that surface.

## Verification

Run research, synthesis, and evidence-pipeline tests.

## Child DOX Index

| Path | Purpose |
|------|---------|
| `service.py` | Owns durable research operations and evidence admission. |
| `result_codec.py` | Canonical result, indexing, visibility, and internal payload codecs. |
| `discovery_candidates.py` | Bounded local/provider candidate discovery under source policy. |
| `workflow.py` | Bounded autonomous acquisition and explicit workflow composition. |
| `span_verification.py` | Verify-then-persist excerpt admission; receives `SpanVerificationPorts`, never the service. Verification must precede persistence. |
| `commands.py` | Typed `ResearchCommand` / `ResearchResult` domain contracts. |
