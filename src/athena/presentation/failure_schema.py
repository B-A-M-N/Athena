"""Structured failure DTOs carried across the presentation transport seam.

Split out of :mod:`athena.presentation.schema` at a real ownership boundary:
schema.py owns the versioned frame contract the Rust decoder reads, while
this module owns the failure envelope a frame carries when a projection
stage could not produce output.

Keeping the failure shape separate means the frame's wire schema can stay
versioned independently of the diagnostic payload inside it. The envelope is
a DTO only -- it records what failed and how badly, and confers no authority
to retry, degrade, or continue.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from athena.protocol.failure import FailureInfo

__all__ = ["ProjectionFailure", "ProjectionFailurePayload", "failure_envelope"]


@dataclass(frozen=True)
class ProjectionFailure:
    """Structured failure envelope carried by a projection frame."""

    reason: str = ""
    stage: str = ""
    kind: str = ""
    code: str = ""
    fatal: bool = False

    def as_dict(self) -> ProjectionFailurePayload:
        return {
            "reason": self.reason,
            "stage": self.stage,
            "kind": self.kind,
            "code": self.code,
            "fatal": self.fatal,
        }


class ProjectionFailurePayload(TypedDict):
    """JSON shape of the structured failure envelope in a bridge frame."""

    reason: str
    stage: str
    kind: str
    code: str
    fatal: bool


def failure_envelope(
    reason: object = "",
    stage: object = "",
    *,
    kind: object = "",
    code: object = "",
    fatal: bool = False,
) -> ProjectionFailure:
    """Serialize explicit failure facts without classifying message text."""
    info = FailureInfo(
        message=str(reason or ""),
        stage=str(stage or ""),
        kind=str(kind or ""),
        code=str(code or ""),
        fatal=fatal,
    )
    return ProjectionFailure(
        reason=info.message,
        stage=info.stage,
        kind=info.kind,
        code=info.code,
        fatal=info.fatal,
    )
