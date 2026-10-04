"""File-backed skill discovery: roots, scopes, and filenames.

Split out of :class:`~athena.skills.loader.SkillLoader` at a real ownership
boundary: the loader owns parsing, validation, and snapshot lifecycle; this
module owns *finding* the candidate files and deciding which scope each one
belongs to.

Scope precedence matters and is deliberate: bundled content ranks above
user content, which ranks above project content, so a project file can never
shadow a bundled one of the same ``(name, version)``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

__all__ = [
    "SCOPE_ORDER",
    "SKILL_FILENAMES",
    "iter_skill_roots",
    "scope_for",
    "skill_filename",
]

#: Precedence rank; lower wins when two scopes declare the same skill.
SCOPE_ORDER = {"bundled": 0, "user": 1, "project": 2}

#: Accepted on-disk names, in preference order.
SKILL_FILENAMES = frozenset({"SKILL.md", "skill.md"})


def scope_for(pth, project_dir, user_dir, bundled_dir) -> str:
    """Classify one skill path by which configured root contains it."""

    def under(cfg) -> bool:
        try:
            return cfg is not None and Path(pth).resolve().is_relative_to(Path(cfg).resolve())
        except Exception:
            return False

    if under(project_dir):
        return "project"
    if under(user_dir):
        return "user"
    if under(bundled_dir):
        return "bundled"
    return "local"


def iter_skill_roots(root: Path) -> Iterator[Path]:
    """Yield every directory under ``root`` that holds a skill file."""
    if not root.is_dir():
        return
    for candidate in root.rglob("*"):
        if candidate.is_file() and candidate.name in SKILL_FILENAMES:
            yield candidate.parent


def skill_filename(skill_root: Path) -> str:
    """The skill filename present in this directory, or the default name."""
    for name in ("SKILL.md", "skill.md"):
        if (skill_root / name).is_file():
            return name
    return "SKILL.md"
