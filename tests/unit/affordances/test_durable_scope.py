"""Durable ownership rules for a generated capability.

Split from `GeneratedCapabilityStore.save` into
`athena.affordances.durable_scope`.  Both rules are fail-closed and are
pinned here:

* a durable record must name its owner, and its declared scope must match
  that owner;
* an existing record cannot be re-homed. The one sanctioned move is
  **candidate promotion**: a task-scoped candidate whose task is the recorded
  owner may be promoted to project or user scope.
"""

from __future__ import annotations

import pytest

from athena.affordances.durable_scope import (
    DURABLE_SCOPES,
    is_candidate_promotion,
    validate_canary_revert,
    validate_durable_scope,
    validate_ownership,
)
from athena.affordances.models import AffordanceScope


def _cap(**over):
    base = dict(
        id="cap-1",
        scope=AffordanceScope.PROJECT,
        project_scope=None,
        user_scope=None,
        task_scope=None,
        provenance={},
    )
    base.update(over)
    from types import SimpleNamespace

    return SimpleNamespace(**base)


def _existing(*, scope, owner):
    return {"scope": scope, "owner": owner}


class TestDurableScope:
    def test_a_record_without_an_owner_is_refused(self):
        with pytest.raises(ValueError, match="requires an owner"):
            validate_durable_scope(_cap(), owner="", scope_type=AffordanceScope)

    @pytest.mark.parametrize("scope", list(DURABLE_SCOPES))
    def test_each_durable_scope_is_accepted_with_a_matching_owner(self, scope):
        cap = _cap(
            scope=AffordanceScope(scope),
            project_scope="proj" if scope == "project" else None,
            user_scope="user" if scope == "user" else None,
            task_scope="task" if scope == "candidate" else None,
        )
        owner = {"project": "proj", "user": "user", "candidate": "task"}[scope]
        validate_durable_scope(cap, owner=owner, scope_type=AffordanceScope)

    def test_a_mismatched_scope_owner_is_refused(self):
        with pytest.raises(ValueError, match="does not match"):
            validate_durable_scope(
                _cap(project_scope="other"), owner="proj", scope_type=AffordanceScope
            )

    @pytest.mark.parametrize(
        "scope", [AffordanceScope.SCRATCH, AffordanceScope.TASK, AffordanceScope.SYSTEM]
    )
    def test_a_non_durable_scope_is_refused(self, scope):
        """Scratch, task, and system scopes are not durable ownership scopes."""
        cap = _cap(scope=scope)
        with pytest.raises(ValueError, match="only candidate/project/user"):
            validate_durable_scope(cap, owner="o", scope_type=AffordanceScope)

        cap = _cap(scope=scope)
        with pytest.raises(ValueError, match="only candidate/project/user"):
            validate_durable_scope(cap, owner="o", scope_type=AffordanceScope)


class TestOwnership:
    def test_a_new_record_has_no_conflict(self):
        validate_ownership(
            _cap(project_scope="proj"), None, owner="proj", scope_type=AffordanceScope
        )

    def test_resaving_under_the_same_owner_is_allowed(self):
        validate_ownership(
            _cap(project_scope="proj"),
            _existing(scope="project", owner="proj"),
            owner="proj",
            scope_type=AffordanceScope,
        )

    def test_rehoming_to_another_owner_is_refused(self):
        with pytest.raises(ValueError, match="owned by another scope"):
            validate_ownership(
                _cap(project_scope="proj"),
                _existing(scope="project", owner="someone-else"),
                owner="proj",
                scope_type=AffordanceScope,
            )


class TestCandidatePromotion:
    def _candidate(self):
        return _cap(
            scope=AffordanceScope.PROJECT,
            project_scope="proj",
            task_scope="task-1",
            provenance={"task_id": "task-1"},
        )

    def test_a_task_candidate_owned_by_the_task_may_be_promoted(self):
        assert is_candidate_promotion(
            self._candidate(),
            _existing(scope="candidate", owner="task-1"),
            owner="proj",
            scope_type=AffordanceScope,
        )

    def test_promotion_from_another_task_is_refused(self):
        assert not is_candidate_promotion(
            self._candidate(),
            _existing(scope="candidate", owner="task-2"),
            owner="proj",
            scope_type=AffordanceScope,
        )

    def test_promotion_does_not_bypass_ownership(self):
        """A promotion from a task this owner does not hold is still refused."""
        cap = self._candidate()
        with pytest.raises(ValueError, match="owned by another scope"):
            validate_ownership(
                cap,
                _existing(scope="candidate", owner="task-2"),
                owner="proj",
                scope_type=AffordanceScope,
            )


class TestCanaryRevert:
    """A canary revert is an atomic restore; it must not cross a boundary."""

    def _canary(self, **over):
        base = {
            "id": "cap-2",
            "lifecycle_state": "CANARY",
            "family_id": "fam-1",
            "supersedes": ["cap-1"],
            "lifecycle_history": [],
        }
        base.update(over)
        return base

    def _predecessor(self, **over):
        base = {
            "id": "cap-1",
            "lifecycle_state": "PROMOTED",
            "family_id": "fam-1",
            "lifecycle_history": [],
        }
        base.update(over)
        return base

    def _rows(self, *, scope="proj", owner="proj"):
        return ({"scope": scope, "owner": owner}, {"scope": scope, "owner": owner})

    def test_a_valid_revert_is_allowed(self):
        canary_row, pred_row = self._rows()
        validate_canary_revert(
            self._canary(),
            self._predecessor(),
            "cap-1",
            owner="proj",
            canary_row=canary_row,
            predecessor_row=pred_row,
        )

    def test_revert_across_owners_is_refused(self):
        canary_row, pred_row = self._rows()
        with pytest.raises(ValueError, match="outside the durable owner boundary"):
            validate_canary_revert(
                self._canary(),
                self._predecessor(),
                "cap-1",
                owner="someone-else",
                canary_row=canary_row,
                predecessor_row=pred_row,
            )

    def test_revert_across_scopes_is_refused(self):
        canary_row = {"scope": "proj", "owner": "proj"}
        pred_row = {"scope": "user", "owner": "proj"}
        with pytest.raises(ValueError, match="outside the durable owner boundary"):
            validate_canary_revert(
                self._canary(),
                self._predecessor(),
                "cap-1",
                owner="proj",
                canary_row=canary_row,
                predecessor_row=pred_row,
            )

    def test_only_a_canary_record_may_be_reverted(self):
        canary_row, pred_row = self._rows()
        with pytest.raises(ValueError, match="only a durable CANARY"):
            validate_canary_revert(
                self._canary(lifecycle_state="PROMOTED"),
                self._predecessor(),
                "cap-1",
                owner="proj",
                canary_row=canary_row,
                predecessor_row=pred_row,
            )

    def test_records_from_different_families_are_refused(self):
        canary_row, pred_row = self._rows()
        with pytest.raises(ValueError, match="one family"):
            validate_canary_revert(
                self._canary(),
                self._predecessor(family_id="other"),
                "cap-1",
                owner="proj",
                canary_row=canary_row,
                predecessor_row=pred_row,
            )

    def test_an_unrelated_predecessor_cannot_be_restored(self):
        """A revert must restore something the canary actually superseded."""
        canary_row, pred_row = self._rows()
        with pytest.raises(ValueError, match="does not declare"):
            validate_canary_revert(
                self._canary(supersedes=[]),
                self._predecessor(),
                "cap-1",
                owner="proj",
                canary_row=canary_row,
                predecessor_row=pred_row,
            )
