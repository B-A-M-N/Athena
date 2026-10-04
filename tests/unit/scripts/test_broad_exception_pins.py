"""How the hash-pinned broad-exception policy decides what is reviewed.

`docs/broad-exception-policy.json` pins each reviewed legacy catch by the
sha256 of its file. The pin is what keeps a *reviewed* broad catch reviewed:
any edit invalidates it, so a new or changed catch cannot quietly join the
recovery paths.

Refactors that only move code -- renaming an attribute, extracting a helper
-- still change the digest and therefore still fail the lane. That is
deliberate: the reviewer must re-confirm the rationale for the file as it now
reads. Twice in this session a refactor silently staled a pin, so the
mechanism is pinned here.

The committed policy also carries a large pre-existing drift backlog
(staleness, one missing file, pins whose catch no longer exists). That backlog
is separate pre-existing debt; these tests assert the *mechanism* works rather
than failing on it.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

POLICY = Path("docs/broad-exception-policy.json")


@pytest.fixture(scope="module")
def policy() -> dict:
    return json.loads(POLICY.read_text(encoding="utf-8"))


def _broad_catches(text: str) -> list[int]:
    tree = ast.parse(text)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None or (
            isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"}
        ):
            found.append(node.lineno)
    return sorted(found)


def _pin_holds(rel: str, files: dict) -> bool:
    path = Path(rel)
    if not path.is_file():
        return False
    digest = hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    return files[rel].get("sha256") == digest


def test_policy_is_well_formed(policy):
    assert policy["default_action"] == "fail_on_new_or_changed_unclassified_broad_catch"
    assert policy["files"], "the policy must pin at least one reviewed file"


def test_every_pin_carries_a_rationale(policy):
    """A pin with no stated reason grants nothing."""
    for rel, entry in policy["files"].items():
        assert str(entry.get("rationale") or "").strip(), f"{rel} has no rationale"


def test_drift_invalidates_a_pin(tmp_path):
    """Editing a pinned file must invalidate the review.

    This is the property that broke twice in this session: a mechanical
    refactor left the rationale in place while the digest no longer matched.
    """
    target = tmp_path / "m.py"
    target.write_text("try:\n    pass\nexcept Exception:\n    pass\n")
    files = {str(target): {"rationale": "reviewed", "sha256": "0" * 64}}

    assert _pin_holds(str(target), files) is False

    files[str(target)]["sha256"] = hashlib.sha256(
        target.read_text(encoding="utf-8").encode("utf-8")
    ).hexdigest()
    assert _pin_holds(str(target), files) is True

    # A further edit -- even one that adds no catch -- invalidates it again.
    target.write_text("try:\n    pass\nexcept ValueError:\n    pass\n")
    assert _pin_holds(str(target), files) is False


def test_a_pin_for_a_missing_file_does_not_hold(tmp_path):
    files = {str(tmp_path / "gone.py"): {"rationale": "r", "sha256": "0" * 64}}
    assert _pin_holds(str(tmp_path / "gone.py"), files) is False


def test_broad_catch_detection_matches_the_rule_shapes():
    """The detector must recognise exactly what the rule flags."""
    assert _broad_catches("try:\n    pass\nexcept Exception:\n    pass\n") == [3]
    assert _broad_catches("try:\n    pass\nexcept BaseException:\n    pass\n") == [3]
    assert _broad_catches("try:\n    pass\nexcept:\n    pass\n") == [3]
    assert _broad_catches("try:\n    pass\nexcept ValueError:\n    pass\n") == []
