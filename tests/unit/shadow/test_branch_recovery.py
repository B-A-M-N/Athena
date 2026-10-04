"""Restart reconciliation rules for persisted shadow branches.

Extracted from `ShadowEngine._load_branches` into
`athena.shadow.branch_recovery`.  Both rules are fail-closed and both are
pinned here directly rather than only through a restart integration path:

* a branch whose verification certificate no longer validates is demoted --
  it must not resume as verified and commit;
* an in-flight branch whose shadow workspace vanished is demoted, because its
  plan refers to files that no longer exist.
"""

from __future__ import annotations

import os

from athena.shadow.branch_recovery import (
    IN_FLIGHT_STATUSES,
    STALE_CERTIFICATE,
    reconcile_branch_record,
)


def _record(**overrides):
    base = {
        "id": "branch-1",
        "status": "VERIFIED",
        "verification_certificate": {},
    }
    base.update(overrides)
    return base


class TestCertificateIntegrity:
    def test_unverifiable_certificate_demotes_a_verified_branch(self):
        record = _record(
            verification_certificate={"certificate_hash": "not-a-real-hash", "payload": {}}
        )
        status, changed = reconcile_branch_record(record, shadow_root=os.getcwd())
        assert status == "RECOVERY_REQUIRED"
        assert changed is True
        assert record["commit_state"] == STALE_CERTIFICATE
        assert "integrity check failed" in record["error"]

    def test_committed_branch_with_a_bad_certificate_is_also_demoted(self):
        """A committed branch whose proof no longer validates is not trusted."""
        record = _record(
            status="COMMITTED",
            verification_certificate={"certificate_hash": "bad", "payload": {}},
        )
        status, changed = reconcile_branch_record(record, shadow_root=os.getcwd())
        assert status == "RECOVERY_REQUIRED"
        assert changed is True

    def test_absent_certificate_leaves_status_alone(self):
        """A branch with no certificate claim is not demoted for that reason."""
        status, changed = reconcile_branch_record(
            _record(status="PROPOSED"), shadow_root=os.getcwd()
        )
        assert status == "PROPOSED"
        assert changed is False


class TestMissingShadowWorkspace:
    def test_in_flight_branch_without_a_workspace_is_demoted(self):
        record = _record(status="VERIFIED")
        status, changed = reconcile_branch_record(record, shadow_root="/nonexistent/shadow/root")
        assert status == "RECOVERY_REQUIRED"
        assert changed is True
        assert "shadow workspace is missing" in record["error"]

    def test_present_workspace_leaves_status_alone(self):
        record = _record(status="VERIFIED")
        status, changed = reconcile_branch_record(record, shadow_root=os.getcwd())
        assert status == "VERIFIED"
        assert changed is False

    def test_terminal_branch_is_not_demoted_for_a_missing_workspace(self):
        """A committed branch's outcome is history, not in-flight work."""
        record = _record(status="COMMITTED")
        status, changed = reconcile_branch_record(record, shadow_root="/nonexistent/shadow/root")
        assert status == "COMMITTED"
        assert changed is False

    def test_in_flight_statuses_cover_the_expected_set(self):
        assert set(IN_FLIGHT_STATUSES) == {"PROPOSED", "EXECUTING", "VERIFIED", "COMMITTING"}
