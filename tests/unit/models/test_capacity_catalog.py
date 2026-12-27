"""AVI-R92-016-U2: the declarative model-capacity catalog fills missing
discovery limits so admission's fail-closed check no longer rejects
second turns on discovery-poor endpoints (NIM), without weakening the
check itself: discovered values always win, explicit model_profile
overrides still apply after the catalog.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from athena.models.capacity_catalog import (  # noqa: E402
    catalog_entries,
    known_capacity_for,
    merge_known_capacity,
)
from athena.models.inventory import normalize_model  # noqa: E402
from athena.protocol.models import ModelInfo  # noqa: E402


def _info(model_id: str, **overrides):
    return ModelInfo(id=model_id, provider="openai-compat", **overrides)


def test_known_nim_model_resolves_capacity():
    assert known_capacity_for("mistralai/mistral-large-4-1t-a52b") == (131_072, 32_768)
    assert known_capacity_for("meta/llama-3.3-70b-instruct") == (131_072, 32_768)


def test_unknown_model_has_no_capacity():
    assert known_capacity_for("somevendor/totally-unknown-model") is None


def test_merge_fills_missing_limits():
    merged = merge_known_capacity(_info("mistralai/mistral-large-4-1t-a52b"))
    assert merged.context_limit == 131_072
    assert merged.max_output_tokens == 32_768


def test_merge_never_overwrites_discovered_values():
    merged = merge_known_capacity(
        _info("mistralai/mistral-large-4-1t-a52b", context_limit=4_096, max_output_tokens=1_024)
    )
    assert merged.context_limit == 4_096
    assert merged.max_output_tokens == 1_024


def test_normalize_model_applies_catalog_then_profile():
    # The merge is fill-only at every stage (discovery → catalog → profile):
    # the first stage that supplies a value wins, and nothing overwrites
    # discovered facts. A deployment with a DIFFERENT served window must use
    # a model id the catalog does not match, so the profile supplies it.
    descriptor = normalize_model(
        _info("deployment-specific-model-slug"),
        model_profile=type("P", (), {"context_window": 16_384, "output_limit": 8_192})(),
    )
    assert descriptor.info.context_limit == 16_384
    assert descriptor.info.max_output_tokens == 8_192

    plain = normalize_model(_info("mistralai/mistral-large-4-1t-a52b"))
    assert plain.info.context_limit == 131_072
    assert plain.info.max_output_tokens == 32_768


def test_admission_capacity_reason_now_passes_for_known_model():
    from athena.models.admission import ModelAdmission

    requirements = type("R", (), {"minimum_context_window_tokens": 16_700, "requested_output_tokens": None})()
    info = merge_known_capacity(_info("mistralai/mistral-large-4-1t-a52b"))
    # The second-turn context requirement no longer fails as "unknown".
    assert info.context_limit is not None
    assert info.context_limit >= requirements.minimum_context_window_tokens
    reason = ModelAdmission.capacity_reason(info, requirements)
    assert reason != "context capacity unknown"


def test_catalog_is_nonempty_and_documented():
    entries = catalog_entries()
    assert any("mistral-large" in key for key in entries)
    assert all(context > 0 and output > 0 for context, output in entries.values())
