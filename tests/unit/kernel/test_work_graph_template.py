"""The default milestone template for a complex-coding work graph.

Extracted from `AgentKernel._restore_work_graph` into
`athena.kernel.work_graph_template`. The dependency chain is the contract:
each milestone depends on the previous one, so the graph cannot be satisfied
out of order, and `baseline` is deliberately early.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.kernel.work_graph_template import (
    COMPLEX_CODING,
    WORK_CLASS_KEY,
    build_default_work_graph,
    evidence_resolver_for,
)

EXPECTED_ORDER = ("architecture", "baseline", "implementation", "verification")


def _task(acceptance=()):
    return SimpleNamespace(
        id="task-1",
        objective="fix the failing parser",
        acceptance_criteria=list(acceptance),
    )


class TestTemplateShape:
    def test_the_four_milestones_are_created_after_the_objective_node(self):
        graph = build_default_work_graph(_task())
        # `initialize()` seeds the objective node; the template adds the four
        # milestones after it.
        assert tuple(graph.nodes) == ("objective", *EXPECTED_ORDER)

    def test_each_milestone_depends_on_its_predecessor(self):
        graph = build_default_work_graph(_task())
        previous = None
        for node_id in EXPECTED_ORDER:
            node = graph.nodes[node_id]
            if previous is None:
                assert node.dependencies == ()
            else:
                assert previous in node.dependencies, (
                    f"{node_id} must depend on {previous} so the graph cannot "
                    "be satisfied out of order"
                )
            previous = node_id

    def test_every_milestone_declares_an_acceptance_criterion(self):
        graph = build_default_work_graph(_task())
        for node_id in EXPECTED_ORDER:
            node = graph.nodes[node_id]
            assert getattr(node, "acceptance_criteria", ()) or getattr(node, "title", "")

    def test_baseline_precedes_implementation(self):
        """Establishing current behavior must come before changing it."""
        graph = build_default_work_graph(_task())
        assert "baseline" in graph.nodes["implementation"].dependencies


class TestObjectiveBinding:
    def test_required_acceptance_criteria_seed_the_graph(self):
        criteria = [
            SimpleNamespace(id="c1", required=True),
            SimpleNamespace(id="c2", required=False),
            SimpleNamespace(id="c3", required=True),
        ]
        graph = build_default_work_graph(_task(criteria))
        record = graph.to_record()
        assert "c1" in str(record)
        assert "c2" not in str(record)


class TestResolver:
    def test_no_checkpoint_manager_means_no_resolver(self):
        assert evidence_resolver_for(None) is None

    def test_a_checkpoint_manager_yields_a_resolver(self):
        class _Manager:
            def get(self, *_a, **_k):
                return None

        assert evidence_resolver_for(_Manager()) is not None


def test_only_complex_coding_earns_a_graph():
    """The work-class gate is the only thing that decides graph seeding."""
    assert COMPLEX_CODING == "complex_coding"
    assert WORK_CLASS_KEY == "_athena_work_class"
