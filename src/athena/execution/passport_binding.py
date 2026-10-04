"""Environment-passport binding for execution backends.

Split out of :class:`~athena.execution.backend_catalog.BackendCatalog` at a
real ownership boundary: the catalog owns the inventory; this module owns
deciding whether a backend's passport actually *binds* to the release and
environment it claims.

Binding is checked, not assumed. A passport that describes a different release
SHA, run, or environment is recorded as ``unverified`` with its errors
retained rather than being accepted or silently rejected -- the record stays
readable so the operator can see exactly what did not match. An unverified
passport can never promote a backend to proven; that check lives in the
catalog's proof projection.
"""

from __future__ import annotations

from typing import Any, Mapping

from athena.execution.conformance import passport_binding_errors

__all__ = ["bind_passport", "proof_fields"]


def bind_passport(
    passport: Mapping[str, Any],
    *,
    backend: str,
    expected_release_sha: str | None = None,
    expected_release_run_id: str | None = None,
    expected_environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    record = dict(passport)

    errors = passport_binding_errors(
        record,
        backend=backend,
        expected_release_sha=expected_release_sha,
        expected_release_run_id=expected_release_run_id,
        expected_environment=expected_environment,
    )

    record["binding_status"] = "verified" if not errors else "unverified"

    record["binding_errors"] = list(errors)

    return record


def proof_fields(passports: dict[str, dict[str, Any]], name: str) -> dict[str, Any]:
    """Project a backend passport into its proof-status fields.

    A backend counts as proven only when its passport both passed (``PASS``) and
    actually bound to this release and environment. Either half missing leaves
    it unverified -- a passing passport for the wrong build is not proof.
    """
    passport = passports.get(name)
    status = str(passport.get("status") or "") if passport else ""
    binding_status = str(passport.get("binding_status") or "") if passport else ""
    return {
        "proof_status": "verified"
        if status == "PASS" and binding_status == "verified"
        else "unverified",
        "passport_status": status or None,
        "passport_binding_status": binding_status or None,
        "passport_binding_errors": list(passport.get("binding_errors") or ()) if passport else [],
    }
