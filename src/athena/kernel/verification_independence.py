"""F4: proportional verification-independence gate.

Extracted from :mod:`athena.kernel.verifiers` at a real ownership boundary:
oracle-channel policy is an assurance property, not a per-verifier mechanic.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.protocol.tasks import VerificationIndependence

_logger = logging.getLogger("athena.kernel")

__all__ = ["_independence_satisfied"]


def _independence_satisfied(
    spec: Any,
    task: Any,
    verification_environment: Any,
    criterion_id: str,
) -> bool:
    """Return whether the verifier channel meets the criterion's independence floor.

    P1-02: a different string label alone is not proof of mechanism
    separation. INDEPENDENT_ORACLE requires trusted provenance that the
    verification environment is a distinct oracle channel; this boundary
    fails closed when that provenance is absent.
    """
    required = getattr(spec, "required_independence", None)
    if required is None or required is VerificationIndependence.NONE:
        return True
    if required is not VerificationIndependence.INDEPENDENT_ORACLE:
        # Unknown/legacy value fails closed rather than silently disabling
        # the gate.
        _logger.warning(
            "criterion %s has unsupported independence requirement %r; refusing verification",
            criterion_id,
            required,
        )
        return False
    # P1-02: trusted provenance must establish that the verification channel
    # is an independently controlled oracle, not merely a differently named
    # producer channel.
    # P0-review: provenance is a typed contract, not a duck-typed attribute.
    # Only the service-owned VerificationEnvironment type carries this
    # authority; a mock or forged object cannot satisfy the gate.
    from athena.execution.environment import VerificationEnvironment

    if not isinstance(verification_environment, VerificationEnvironment):
        _logger.warning(
            "criterion %s requires independent oracle; verification environment is not the "
            "trusted service-owned type",
            criterion_id,
        )
        return False
    if not verification_environment.independent_oracle:
        _logger.warning(
            "criterion %s requires independent oracle; verification environment lacks trusted "
            "independent-oracle provenance",
            criterion_id,
        )
        return False
    return True
