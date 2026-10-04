# Capabilities

## Purpose

Capabilities expose governed, typed effects through Athena's canonical
invocation path.

## Ownership

`CapabilityDispatcher` coordinates admission, policy/effect evaluation,
approval, invocation, recording, batching, caching, and failure reporting.

## Local Contracts

- There is one canonical capability invocation path.
- Exact schemas and effect envelopes are enforced before execution.
- Policy and approval cannot be bypassed by generated, remote, research, or pack contributions.
- Capability implementations do not become reasoning authorities.
- Runtime complex-operation escalation records that a task needs a sticky
  candidate; RealityGate alone creates/translates/retains candidate workspaces.
- `PreparedCapabilityCall` is carried explicitly through dispatch; there is no
  ambient by-call-id prepared snapshot that could be replayed after reuse.

## Work Guidance

Extract dispatcher mechanisms as collaborators, not alternate dispatchers.
Keep generic schema compilation in a neutral utility below capability,
affordance, and workflow packages.

## Verification

Run capability, policy, security, and dispatch-many tests.

## Child DOX Index

| Path | Contract |
|------|----------|
| `research_contract.py` | Model-facing research schema and effect envelope; keep independent from implementation code. |
| `research.py` | Thin adapter that sends model requests to `research.service`. |
| `synthesis_operations.py` | Owned inspect/deprecate lifecycle handlers subordinate to `SynthesisCapability`. |
| `synthesis_admission.py` | Synthesis operation admission/dispatch coordination subordinate to `SynthesisCapability` and the canonical dispatcher. |
| `synthesis_descriptor.py` | Static model-facing synthesis descriptor/schema; no engine, fabric, policy, or execution authority. |
| `synthesis_results.py` | Canonical result construction shared by synthesis operation handlers; no admission or execution authority. |
| `synthesis_support.py` | Deterministic fixture/dependency merging shared by synthesis candidate workflows; no engine or registry authority. |
| `synthesis_candidate_builder.py` | Repair and contract-migration candidate construction; it performs no validation, registration, or promotion. |
| `synthesis_revalidation.py` | Revalidation workflow for unchanged generated capabilities; it owns no engine, fabric, or policy authority. |
| `synthesis_validation_admission.py` | Engine validation and generated-record admission; it delegates authority to the existing engine and fabric. |
| `dispatch_retry.py` | Bounded read-only invocation retry and diagnostic emission; subordinate to `CapabilityDispatcher`. |
| `capsule_effects.py` | Admission-time effect analysis for validated portable capsule graphs; no execution or policy authority. |
| `capsule_codec.py` | Content-addressed capsule encoding and validation; no capability or execution authority. |
| `workflow_effects.py` | Admission-time effect analysis for owner-scoped workflow graphs; no execution or policy authority. |
| `workflow_workspace.py` | Bounded off-loop disposable-workspace staging and cancellation-safe cleanup for workflow trials/replays. |
| `workflow_graph.py` | Owner-scoped reachable workflow graph loading for workflow admission and execution. |
| `dispatch_result_cache.py` | Health, result-observation, failure-memory, and bounded result-cache mechanics subordinate to `CapabilityDispatcher`. |
| `reflection_permissions.py` | Read-only policy/approval projection subordinate to `CapabilityReflection`; it grants no authority. |
| `reflection_inventory.py` | Bounded host/repository inventory projection subordinate to `CapabilityReflection`; it grants no authority. |
| `reflection_host_inventory.py` | Host-inventory composition subordinate to `CapabilityReflection`; it grants no authority. |
| `reflection_passport.py` | Bounded environment-passport section builders subordinate to `CapabilityReflection`; they grant no authority. |
| `reflection_passport_assembly.py` | Bounded environment-passport composition subordinate to `CapabilityReflection`; it grants no authority. |
| `fusion_operations.py` | Per-operation handlers behind the `fusion` capability. Every handler is task-scoped: `owned_branch` and `checkpoint_owned_by_task` must never be relaxed to allow naming another task's branch or checkpoint. |
- `dispatch_receipt.py` owns the dispatcher-owned proof envelope. Every field
  (resolved effects, resources, execution backend, mutation/external/causal refs)
  is passed in from an Athena authority and never read off the result; loose
  forged keys are stripped so the nested envelope is the only authority.
- `output_progress.py` owns bounded capability progress facts from executor
  output. Always `determinate: False` -- a running observation, never completion.
- `durable_invalidation.py` notifies the invalidation owner that a recorded
  mutation staled claims about a resource. Optional callback; failures never
  retroactively fail the mutation that already happened.
- `execution_preconditions.py` owns whether an execute request is eligible to run.
  Every check fails closed by returning a reason, never raising, and runtime
  availability is checked before anything runs. Timeout is parsed strictly -- a
  non-numeric or non-positive value is refused rather than defaulted.
- `workspace_rules.py` resolves workspace path rules to contained host mounts.
  Paths are realpath-resolved and dropped when they escape the workspace; the
  allow/deny distinction is carried exactly. Toolchain paths are granted only to
  explicitly sandboxed backends, never an arbitrary HOME.
- `contract_rules.py` owns whether a requested contract change is allowed. `repair`
  may not change input or output schema; `migrate_contract` requires an actual
  change; a breaking migration needs explicit operator confirmation and is refused
  when the request originated from a model, whatever the flag says.
- `fixture_inheritance.py` owns which validation cases carry across operations.
  Cases marked `resolved_by_revision` are dropped rather than re-asserted, and
  requested cases have every authority/provenance key stripped and their source
  restamped `model_authored_draft` -- independent authority enters only through the
  service-issued receipt seam.
- `batch_ordering.py` owns whether one dispatch may run beside its siblings. A call
  may parallelize only when independence is *provable*; a resource-ambiguous
  dependency-bearing call cannot show it does not collide with ambient state, so it
  serializes. Nested-dispatch mediators, isolated reality routes, and named-path
  calls bypass the lane. Workflow run/trial use a *separate* envelope lane: their
  implementation awaits child dispatches, and holding the child-operation lane
  across that await is not reentrant -- folding them in would deadlock.
