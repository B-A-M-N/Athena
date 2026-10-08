"""F4: proportional verification-independence gate.

Extracted from :mod:`athena.kernel.verifiers` at a real ownership boundary:
oracle-channel policy is an assurance property, not a per-verifier mechanic.
"""

from __future__ import annotations

import logging
from typing import Any

_logger = logging.getLogger("athena.kernel")

__all__ = ["_independence_satisfied"]


def _independence_satisfied(
    spec: Any,
    task: Any,
    verification_environment: Any,
    criterion_id: str,
) -> bool:
    """Return whether the verifier channel meets the criterion's independence floor."""
    required = str(getattr(spec, "required_independence", "NONE") or "NONE")
    if required != "INDEPENDENT_ORACLE":
        return True
    producer_env = getattr(getattr(task, "workspace", None), "execution_backend", None)
    verifier_env = (
        getattr(verification_environment, "backend", None)
        or getattr(verification_environment, "identity", None)
        if verification_environment is not None
        else None
    )
    if verifier_env is None or str(verifier_env) == str(producer_env):
        _logger.warning(
            "criterion %s requires independent oracle; producer-channel environment %r cannot verify",
            criterion_id,
            producer_env,
        )
        return False
    return True
