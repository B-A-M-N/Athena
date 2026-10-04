# Skills

## Purpose

This package owns durable skill content, selection, validation, candidate review, and lifecycle state.

## Authority And Evidence Boundaries

- `SkillLifecycle` owns durable state transitions and explicit promotion; loaded content does not authorize execution.
- Promotion requires validation and evidence-linked provenance; bundled, project, and user precedence is deterministic.
- The capability and context layers consume `SkillStore`; they must not mutate lifecycle state through private back doors.
- `SkillLoader.refresh()` owns file-backed snapshot replacement and unchanged-version conflict detection; `SkillStore.refresh_file_backed()` reconciles only new versions into lifecycle state. Active task context remains immutable for the current turn.
- `SkillLifecycle` resolves cited candidate evidence against durable task/event records before promotion; invented or missing references remain unproven and fail closed.
- A refinement that widens scope requires multiple resolved observations across at least two observed environments; it cannot silently promote project evidence to user scope.
- Triggering emits exact `SkillApplied` ID/version evidence; context selection alone is availability, not successful use or failure.
- Selection evidence is typed and records task class, environment fingerprint, applicability, and exact revision; outcome evidence separately records application, verification, failure, and cancellation. Proposal confidence is never empirical reliability.
- `applicability.py` owns the hard applicability gates; each unmet gate refuses the skill. Intent labels rank rather than gate unless a skill declares `require_supported_intent`.
- `outcome_evidence.py` owns outcome classification and the reliability signal. Cancellation is neither a pass nor a failure, `passed` is separate from `verified`, and reliability is Laplace-smoothed over verified and failed reuses only.
- Observed failures reduce deterministic selection preference; only lifecycle promotion can change an active skill revision or scope.
- `procedure_evidence.py` owns what a resolved transcript proves about a reusable procedure. Two successful calls establish a trace, not a skill: an explicit process signal **and** an observable verification signal are both required before a draft is proposed, and generated steps must instruct substituting task-local values.
- `candidate_model.py` owns what a *proposed* skill is, as distinct from what
  an active one is. Its identifier is derived from immutable draft content so
  the durable lifecycle can upsert the same proposal after a restart without a
  second mutable identity authority.
- `body_hygiene.py` enforces what an untrusted body may claim (BHV-106). The
  policy is asymmetric: an executable-claim pattern (`eval`, `exec`,
  `os.system`, `subprocess`, download-piped-to-shell) is a hard error, while a
  body that merely *mentions* shell/install/sudo is only a warning, because
  ordinary prose about those is legitimate.
- `frontmatter.py` owns portable `SKILL.md` front-matter parsing. Coercion
  never invents authority: an unparseable trust value falls back to the scope
  default rather than being trusted.
- `discovery.py` owns file-backed skill discovery and scope classification;
  bundled ranks above user, which ranks above project.
- `evidence_rows.py` owns the append-only `skill_evidence` rows. Selection
  evidence is a qualification record, never authority: it carries no task
  transcript and no tool arguments, and never activates a skill.
- `candidate_codec.py` owns the durable candidate row codecs. Malformed
  persisted JSON decodes to an empty value rather than raising, but an
  unparseable trust class falls back to `AGENT_CURATED` rather than being
  trusted at some higher level.
- `store.py` owns the read/refresh facade over the lifecycle. Refreshing is a
  separate, explicit operation: the loader owns parsing and conflict
  detection, and only *new* name/version pairs are reconciled into durable
  state, so changed content under an unchanged version stays report-only.
- Relevance uses a bounded deterministic intent stage (`supported_intents` and `incompatible_intents`) before lexical ranking; no embedding or model reranker is admitted without measured need.

## Verification

- Run skills lifecycle/loader/selector tests plus `./scripts/architecture-lint --quiet`.
