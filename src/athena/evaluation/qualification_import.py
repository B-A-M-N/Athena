"""Validate and import host-qualification evidence receipts.

This module validates evidence, not agents. Importing a report does not
automatically make its reported outcomes trustworthy; the independent oracle
and its evidence still determine task success.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

__all__ = ["validate_qualification_receipt"]


def validate_qualification_receipt(path: Path) -> dict[str, Any]:
    """Validate a host-qualification receipt and return validation results."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"valid": False, "errors": [f"unreadable receipt: {exc}"], "path": str(path)}

    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(record, dict):
        return {"valid": False, "errors": ["receipt must be a JSON object"], "path": str(path)}

    for required in ("action", "source_sha", "run_id", "returncode", "status"):
        if required not in record:
            errors.append(f"missing required field: {required}")

    status = record.get("status")
    if status not in {"PASS", "FAIL", "ENVIRONMENT_UNAVAILABLE"}:
        errors.append(f"unrecognized qualification status: {status}")

    if status == "ENVIRONMENT_UNAVAILABLE":
        warnings.append("environment-unavailable receipts prove no task outcome; not counted as failure or success")

    if record.get("returncode") == 0 and status == "ENVIRONMENT_UNAVAILABLE":
        errors.append("ENVIRONMENT_UNAVAILABLE must not have returncode 0")

    # F05: status and process exit code must be mutually consistent. A
    # contradictory receipt is structurally invalid, not merely suspicious.
    returncode = record.get("returncode")
    if status == "PASS" and returncode != 0:
        errors.append("PASS receipt must have returncode 0")
    if status == "FAIL" and returncode == 0:
        errors.append("FAIL receipt must not have returncode 0")
    if isinstance(returncode, int) and not isinstance(returncode, bool) and returncode < 0:
        warnings.append("negative returncode may indicate signal termination")

    # F04/F05: a non-certifying or dirty-tree receipt must not be importable
    # as qualifying evidence. Certifying flag is authoritative when present.
    if record.get("certifying") is False:
        errors.append("non-certifying receipt (dirty or unidentified source tree)")

    # Check for credential values in the receipt
    credential_env_keys = [
        "FREEINFERENCE_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY", "HERMES_REFEREE_API_KEY",
    ]
    receipt_text = json.dumps(record)
    for key in credential_env_keys:
        value = os.environ.get(key, "")
        if value and value in receipt_text:
            errors.append(f"credential value for {key} leaked into receipt")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "path": str(path),
        "action": record.get("action"),
        "source_sha": record.get("source_sha"),
        "run_id": record.get("run_id"),
        "status": status,
    }
