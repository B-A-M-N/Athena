"""Discovery-recall tests for newly synthesized/third-party capabilities (item 10)."""

from __future__ import annotations


from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityOrigin,
    EffectClass,
    ResourceClass,
)
from athena.affordances.search import CapabilitySearch
from athena.affordances.optimizer import AffordanceOptimizer


def _descriptor(**kwargs) -> CapabilityDescriptor:
    defaults = dict(
        id="mcp_deploy_pipeline",
        description="Deploy the built artifact to the staging environment",
        input_schema={
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["deploy", "rollback"]},
                "artifact_id": {"type": "string"},
                "environment": {"type": "string"},
            },
        },
        effects=frozenset({EffectClass.READ_LOCAL, EffectClass.NETWORK_WRITE}),
        resources=frozenset({ResourceClass.NETWORK}),
        origin=CapabilityOrigin.MCP,
    )
    defaults.update(kwargs)
    return CapabilityDescriptor(**defaults)


class _SearchHarness:
    def __init__(self, descriptors: list[CapabilityDescriptor]) -> None:
        self.descriptors = descriptors

    def records(self):
        return {}

    def list_descriptors(self, **kwargs):
        return self.descriptors

    def prerequisite_status(self, *args, **kwargs):
        return (True, True)


def _search(descriptors, query, mode="automatic_disclosure"):
    harness = _SearchHarness(descriptors)
    return CapabilitySearch(
        records=harness.records,
        list_descriptors=harness.list_descriptors,
        prerequisite_status=harness.prerequisite_status,
        optimizer=AffordanceOptimizer(),
    ).search(query, mode=mode)


def test_operation_and_property_names_are_searchable():
    """A query using an operation name finds the capability."""
    results = _search([_descriptor()], "deploy staging")
    assert any(item["id"] == "mcp_deploy_pipeline" for item in results)


def test_input_property_name_is_searchable():
    results = _search([_descriptor()], "artifact_id")
    assert any(item["id"] == "mcp_deploy_pipeline" for item in results)


def test_resource_class_is_searchable_in_explicit_mode():
    """Generic resource tokens may stand alone during explicit search."""
    results = _search([_descriptor()], "network", mode="explicit_reflection_search")
    assert any(item["id"] == "mcp_deploy_pipeline" for item in results)


def test_resource_class_alone_does_not_fill_automatic_disclosure():
    """Generic resource tokens supplement but do not drive automatic mode."""
    results = _search([_descriptor()], "network")
    assert not any(item["id"] == "mcp_deploy_pipeline" for item in results)


def test_unrelated_query_still_excluded():
    results = _search([_descriptor()], "completely unrelated nonsense words here")
    assert not any(item["id"] == "mcp_deploy_pipeline" for item in results)


def test_generated_capability_with_representative_inputs_discoverable():
    """A generated capability whose description uses different vocabulary is
    still discoverable via its property/operation index."""
    d = _descriptor(
        id="synth_lock_versions",
        description="Pins dependency versions for reproducible builds",
        input_schema={
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["pin", "lock"]},
                "package": {"type": "string"},
            },
        },
        origin=CapabilityOrigin.GENERATED,
    )
    results = _search([d], "lock package versions")
    assert any(item["id"] == "synth_lock_versions" for item in results)
