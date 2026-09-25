from __future__ import annotations

from athena.protocol.tasks import TaskSpec, VerificationType
from athena.verification import VerificationPlanner


def test_planner_selects_stable_independent_project_probes():
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="change source"),
        {
            "commands": {
                "python": ("python", "python -m pytest", "ruff check", "mypy"),
                "javascript": ("npm test", "npm run build"),
            }
        },
    )

    assert [item.verification.command for item in plan.criteria] == [
        "python -m pytest",
        "ruff check",
        "mypy",
        "npm run build",
        "npm test",
    ]
    assert all(item.verification.type is VerificationType.COMMAND for item in plan.criteria)
    assert "python" in plan.skipped_commands


def test_planner_rejects_shell_composition_from_profile_catalog():
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="change source"),
        {"commands": {"python": ("pytest && rm -rf /", "pytest")}},
    )

    assert [item.verification.command for item in plan.criteria] == ["pytest"]
    assert plan.skipped_commands == ("pytest && rm -rf /",)


def test_planner_keeps_impacted_tests_as_project_resources():
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="change source"),
        {"commands": {"python": ("pytest",)}},
        changed_resources=("src/app.py",),
        impact={
            "affected_tests": ["tests/test_app.py"],
            "index_revision": "idx-1",
        },
    )

    assert plan.impacted_tests == ("tests/test_app.py",)
    assert plan.index_revision == "idx-1"
    assert plan.pre_change_revision == "idx-1"
    assert plan.objective_obligations == ()


def test_planner_records_required_objective_obligations_and_uncovered_proof():
    from athena.protocol.tasks import Criterion, TaskSpec, VerificationSpec, VerificationType

    criterion = Criterion(
        id="behavior",
        description="requested parser edge case remains supported",
        verification=VerificationSpec(type=VerificationType.MANUAL),
    )
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="repair parser", acceptance_criteria=(criterion,)),
        {"commands": {"python": ("python -m pytest",)}},
        changed_resources=("src/parser.py",),
        impact={"affected_tests": ["tests/test_parser.py"], "index_revision": "idx-1"},
    )

    assert plan.objective_obligations == (
        {
            "obligation_id": "behavior",
            "description": "requested parser edge case remains supported",
            "required": True,
            "proof_ids": ["behavior"],
            "independence": "unproven",
            "supporting_project_tests": ["tests/test_parser.py"],
        },
    )
    assert plan.uncovered_obligations == ("behavior",)


def test_profiler_does_not_turn_installed_tools_into_acceptance_gates_without_tests(tmp_path):
    from athena.project.profile import ProjectInspector

    (tmp_path / "app.py").write_text("value = 1\n", encoding="utf-8")
    profile = ProjectInspector().inspect(str(tmp_path))
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="report observed state"),
        profile,
    )

    assert plan.criteria == ()
    assert profile.commands == {"python": ("python",)}


def test_python_profile_prefers_dependency_free_fixture_runner(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "run_parser_tests.py").write_text("print('ok')\n", encoding="utf-8")

    from athena.project.profile import ProjectInspector

    profile = ProjectInspector().inspect(str(tmp_path))
    assert profile.commands == {
        "python": (
            "python tests/run_parser_tests.py",
            "python -m compileall -q src tests",
        )
    }
    plan = VerificationPlanner().plan(
        TaskSpec(id="task", objective="change source"), profile
    )
    assert set(plan.criterion_categories.values()) == {"test", "build"}


def test_python_test_profile_includes_compile_probe(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_app.py").write_text("def test_x(): pass\n", encoding="utf-8")

    from athena.project.profile import ProjectInspector

    profile = ProjectInspector().inspect(str(tmp_path))
    assert profile.commands == {
        "python": ("python -m pytest", "python -m compileall -q src tests")
    }
