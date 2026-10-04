"""RunState decomposition by data responsibility (audit item 21).

Each substate owns one kind of per-run data. Mechanisms receive only the
substate they consume, which reduces incidental coupling and makes the
restart-persisted vs process-local boundary explicit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from athena.evidence import WorkEvidence
from athena.protocol.context import SubstantiveStrain
from athena.protocol.messages import utcnow
from athena.tasks.work_graph import TaskWorkGraph

__all__ = [
    "RunAccountingState",
    "RecoveryRunState",
    "DiscoveryRunState",
    "WorkProgressState",
    "InferenceRunState",
]


@dataclass
class RunAccountingState:
    """Cost, token, and wall-time accounting (restart-persisted)."""

    iterations: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = field(default_factory=Decimal)
    cost_known: bool = True
    budget_wall_time_remaining_s: float | None = None
    budget_wall_time_checkpoint_s: float = 0.0
    start: datetime = field(default_factory=utcnow)

    @property
    def elapsed_ms(self) -> int:
        return int((utcnow() - self.start).total_seconds() * 1000)


@dataclass
class InferenceRunState:
    """Per-inference-turn identity and correction counters (process-local)."""

    request_id: str | None = None
    provider: str | None = None
    inference_attempt_id: str | None = None
    tool_correction_counts: dict[str, int] = field(default_factory=dict)
    substantive_strain: SubstantiveStrain = field(default_factory=SubstantiveStrain)
    model_escalation: dict[str, Any] | None = None
    model_escalation_outcome_emitted: bool = False


@dataclass
class RecoveryRunState:
    """Speculative and generated-recovery boundaries (process-local)."""

    speculative_failure_records: list[dict[str, Any]] = field(default_factory=list)
    speculative_recovery_attempts: int = 0
    speculative_recovery_rejections: int = 0
    speculative_recovery_pending: bool = False
    speculative_recovery_limit: int = 1
    generated_recovery_records: list[dict[str, Any]] = field(default_factory=list)
    generated_recovery_attempts: int = 0
    generated_recovery_pending: bool = False
    generated_recovery_limit: int = 1
    generated_recovery_original: dict[str, Any] | None = None
    generated_recovery_retried: bool = False
    generated_recovery_retry_status: str = "not_started"
    generated_recovery_retry_error: str | None = None
    generated_recovery_repair_fingerprints: list[str] = field(default_factory=list)


@dataclass
class DiscoveryRunState:
    """Capability discovery and observation projection state (process-local)."""

    capability_needs: list[dict[str, Any]] = field(default_factory=list)
    discovery_gaps: list[dict[str, Any]] = field(default_factory=list)
    interpreter_failure_counts: dict[str, int] = field(default_factory=dict)
    capability_failure_counts: dict[str, int] = field(default_factory=dict)


@dataclass
class WorkProgressState:
    """Work-graph and evidence projection state (process-local)."""

    work_graph: TaskWorkGraph | None = None
    work_evidence: list[WorkEvidence] = field(default_factory=list)
