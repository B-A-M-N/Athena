# Context

## Purpose

Context compiles bounded, provenance-labeled input for inference and durable
digests.

## Ownership

Context owns gathering, ordering, bounding, compression coordination, and
context output. It does not reason, execute, or apply provider-specific policy.

## Local Contracts

- Requirements and evidence predicates must remain neutral and not import kernel authority.
- Provenance and boundedness are preserved through retrieval and compression.
- Context compilation must not silently expand capability or model authority.
- Promoted workflows are bounded, provenance-labeled suggestions; matching workflow descriptions and input schemas may enter ordinary context, but execution still validates required inputs and routes through the workflow capability.
- Adaptive recovery projections are bounded advisory task context, never authorization or execution.
- Strategy selection records are evidence-only: they carry the advisory route, baseline, budget, rollback, and acceptance context without granting action or promotion authority.

## Work Guidance

Extract requirements, retrieval, and digest mechanisms without creating a
second compiler or decision loop.

## Verification

Run context unit tests and kernel seam tests when compiled requirements change.

## Child DOX Index

| Path | Purpose |
|------|---------|
| `requirements.py` | Convert bounded context facts into declarative model requirements |
| `digest_builder.py` | Build bounded hierarchical digest values from compiled context |
| `digest.py` | Compatibility exports for the neutral protocol digest contract |
| `admission.py` | Incremental bounded-context admission, compression, and final accounting |
| `disclosure.py` | Progressive capability disclosure, reflection visibility, and the bounded search-miss fallback |
| `memory_scopes.py` | Memory scope precedence, per-scope degradation isolation, and the explicit outage fallback |
| `research_entries.py` | External research snippets as bounded, non-instruction context entries |
| `block_entries.py` | Operator-attached context blocks as mandatory instruction entries |
- `retrieval_entries.py` projects retrieved memory, skills, and workflows into
  context entries. Every entry is explicitly non-authoritative -- the rendered text
  carries a preamble saying it is informational, not an instruction. Memory entries
  take trust from their own provenance and never inflate it; signature and
  fingerprint lists are truncated so a large record cannot crowd out the objective.
- `attachments.py` normalizes the three attachment shapes (ContentBlock, dict,
  ContextRef) to one canonical path. A resolution failure becomes a visible
  unavailable entry rather than being swallowed, and attachments are mandatory --
  the caller supplied them explicitly.
