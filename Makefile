.PHONY: format format-check static-critical lint typecheck typecheck-ratchet compile test full-test check critical-contracts perf performance scenarios arch-lint outcome-regression live-outcome endurance native-build native-check native-test native-fmt native-clippy native-smoke native-package release-check demo support-matrix-check migration-baseline

UV ?= uv
UV_RUN_DEV := $(UV) run --frozen --extra dev
RUFF := $(UV_RUN_DEV) ruff
MYPY := $(UV_RUN_DEV) mypy
PYTHON := $(UV_RUN_DEV) python
PYTEST := $(UV) run --frozen --extra dev --extra anthropic pytest
ORACLE_COMMAND ?= python tests/competitive/oracle.py
LIVE_OUTCOME_OUTPUT ?= evidence/live-outcome-baseline.json
BENCHMARK_SYSTEMS ?= athena
BENCHMARK_REPLICATES ?= 1
BENCHMARK_CONFIGURATIONS ?= all
CHECK_ARTIFACT_DIR ?= .artifacts/check

format:
	$(RUFF) format src tests

format-check:
	$(RUFF) format --check src tests

static-critical:
	scripts/static-critical

lint:
	$(RUFF) check src tests

typecheck:
	$(MYPY) src/athena

typecheck-strict:
	$(MYPY) src/athena

typecheck-ratchet:
	$(PYTHON) scripts/typecheck-ratchet

compile:
	$(PYTHON) -m compileall -q src tests

test:
	$(PYTEST) -q

# Release-verification infrastructure (audit P1.29/P1.30/P1.32).
# scenarios: run the named scenario families and emit the JSON evidence
#            manifest (scenarios-manifest.json).  Exit 0 iff every REQUIRED
#            scenario passed; declared gaps appear as "missing".
# arch-lint: architecture boundary scan of src/athena.  The historical
#            "EXPECTED RED" note applied to the kernel's `router or
#            ModelRouter(registry)` fallback (P1-23 residual) — that defect
#            is FIXED (router is required and raises on None,
#            src/athena/kernel/kernel.py); the lint is expected GREEN.
scenarios:
	$(PYTHON) scripts/scenarios --output scenarios-manifest.json

# Regenerate the published terminal demo intentionally.  This is not part of
# the read-only merge gate because it updates the canonical GIF artifact.
demo:
	scripts/render-demo

arch-lint:
	$(PYTHON) scripts/architecture-lint

# F06 operational fitness: sustained crash/restart endurance measurement.
# Uses the existing scripts/endurance-runner beta profile.
endurance:
	$(PYTHON) scripts/endurance-runner --profile beta --output evidence/endurance-receipt.json

native-build:
	cargo build --manifest-path native/Cargo.toml --locked --offline

support-matrix-check:
	$(PYTHON) scripts/support-matrix-check

migration-baseline:
	$(PYTHON) scripts/verify-migration-baseline

native-check:
	cargo check --manifest-path native/Cargo.toml --locked --offline

native-fmt:
	cargo fmt --manifest-path native/Cargo.toml -- --check

native-clippy:
	cargo clippy --manifest-path native/Cargo.toml --all-targets --locked --offline -- -D warnings

native-test:
	cargo test --manifest-path native/Cargo.toml --locked --offline

native-package:
	scripts/build-native-package

native-smoke:
	scripts/native-smoke

# Resolve RELEASE_SHA once, build a clean detached worktree at that commit,
# and run the complete release gate there.  A dirty developer checkout is
# intentionally not treated as release evidence.
release-check:
	$(if $(RELEASE_SHA),scripts/release-check --sha "$(RELEASE_SHA)",scripts/release-check) \
		$(if $(RELEASE_EVIDENCE_DIR),--evidence-dir "$(RELEASE_EVIDENCE_DIR)",)

# The default merge gate is deterministic and does not mutate the checkout.
# Use `make format` to apply the formatter and `make test` for the full suite.
# Focused generated-machinery/model-boundary tests stay in the default gate
# because they protect the highest-risk contracts.
#
# Appended (P1.29/P1.30/P1.32): the scenario manifest and the architecture
# lint are part of the gate.  The kernel router-fallback defect that once
# made arch-lint run red is fixed; the lint is part of the GREEN gate.
# Critical correctness contracts (P1.29): invariants protecting state
# transactions, event idempotency, dispatcher controls/provenance, task
# failure/finalization, and projection conformance.  Run on every PR.
critical-contracts:
	$(PYTEST) -q \
		tests/unit/state/test_database.py \
		tests/unit/state/test_task_metadata.py \
		tests/unit/state/test_task_lease.py \
		tests/unit/state/test_event_sequencing.py \
		tests/unit/capabilities/test_dispatch_provenance_scoped.py \
		tests/unit/capabilities/test_dispatcher_operation_contracts.py \
		tests/unit/capabilities/test_dispatch_many_preflight.py \
		tests/unit/tasks/test_failure_propagation.py \
		tests/unit/cli/test_projection_conformance.py \
		tests/unit/synthesis/test_generated_discipline.py

# Performance lane: deterministic SLO counters (model-call counts, query
# counts, data-structure cardinality).  No wall-clock assertions.
performance:
	$(PYTEST) -q tests/performance/

# Deterministic outcome-regression lane (audit F07).  Proves that false
# completion is not counted as success and that intent classification has
# no known proof-floor gaps.  It is not an autonomous-effectiveness
# benchmark; live-provider qualification remains a separate reported lane.
outcome-regression:
	$(PYTEST) -q tests/unit/evaluation/test_benchmark.py tests/unit/test_intent_corpus.py

# Live outcome benchmark (F02/F07). Requires explicit provider credentials
# and an independent oracle. Missing credentials report ENVIRONMENT_UNAVAILABLE,
# not success and not product failure.
live-outcome:
	$(PYTHON) scripts/qualification-preflight
	$(PYTHON) scripts/competitive-benchmark \
		--athena-adapter scripts/athena-competitive-adapter \
		--hermes-adapter scripts/hermes-competitive-adapter \
		--oracle-command "$(ORACLE_COMMAND)" \
		--output "$(LIVE_OUTCOME_OUTPUT)" \
		--systems "$(BENCHMARK_SYSTEMS)" \
		--replicates "$(BENCHMARK_REPLICATES)" \
		--configurations "$(BENCHMARK_CONFIGURATIONS)"

full-test: format-check static-critical lint typecheck compile native-fmt native-clippy
	$(PYTEST) -q

check: format-check lint typecheck-ratchet compile static-critical support-matrix-check migration-baseline
	@set -eu; \
	check_before="$$(git status --porcelain --untracked-files=no)"; \
	check_status() { \
		check_after="$$(git status --porcelain --untracked-files=no)"; \
		if [ "$$check_before" != "$$check_after" ]; then \
			echo "make check modified tracked files" >&2; \
			echo "before:" >&2; echo "$$check_before" >&2; \
			echo "after:" >&2; echo "$$check_after" >&2; \
			return 1; \
		fi; \
	}; \
	trap 'check_status_code=$$?; if ! check_status; then check_status_code=1; fi; exit "$$check_status_code"' EXIT; \
	mkdir -p "$(CHECK_ARTIFACT_DIR)"; \
	$(PYTEST) -q \
		tests/unit/affordances/test_validation.py \
		tests/unit/capabilities/test_synthesis_capability.py \
		tests/unit/synthesis/test_synthesis.py \
		tests/unit/models/test_compat_kernel.py \
		tests/unit/models/test_openai_compat.py \
		tests/unit/models/test_anthropic.py \
		tests/unit/capabilities/test_dispatch_many_preflight.py; \
	$(PYTHON) scripts/scenarios --exclude-family VHS --output "$(CHECK_ARTIFACT_DIR)/scenarios-manifest.json"; \
	$(PYTHON) scripts/architecture-lint
