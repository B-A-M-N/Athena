"""Deterministic probe selection from a project command catalog.

Split out of :class:`~athena.verification.planner.VerificationPlanner` at a
real ownership boundary: the planner assembles the plan, while this module
decides *which* profile commands become acceptance criteria.

Two properties matter and are enforced here rather than by the caller:

* **The catalog is the only source.** Commands are taken from the inspected
  profile, never from task objective text, so an objective can never become
  an implicit shell execution channel.
* **Selection prefers independent probes.** One representative command per
  category is taken first, strongest categories first, so a build-only
  project still gets its build probe and a tested project gets tests before
  a redundant variant.
"""

from __future__ import annotations

from collections.abc import Sequence

__all__ = ["CATEGORY_ORDER", "CATEGORY_TOKENS", "CommandSelection", "select_commands"]

#: Probe strength order.  Tests prove behavior; build/lint prove structure.
CATEGORY_ORDER = ("test", "lint", "typecheck", "build", "check")

#: Tokens that identify which category a catalog command belongs to.
CATEGORY_TOKENS = {
    "test": ("test", "pytest", "unittest", "spec"),
    "lint": ("lint", "ruff", "eslint", "fmt", "format"),
    "typecheck": ("typecheck", "mypy", "pyright", "tsc", "vet"),
    "build": ("build", "compile", "package"),
    "check": ("check", "verify", "validate"),
}

#: Launchers that carry no probe of their own.
_BARE_LAUNCHERS = frozenset({"python", "python3", "node", "go", "cargo", "npm"})

#: Shell operators that would make one catalog entry execute something
#: unrelated to its label.
_SHELL_OPERATORS = ("\n", "\r", "&&", ";", "|", ">", "<")


class CommandSelection:
    """The bounded set of probes chosen from one catalog."""

    __slots__ = ("selected", "skipped")

    def __init__(self, selected: tuple[tuple[str, str], ...], skipped: tuple[str, ...]) -> None:
        self.selected = selected
        self.skipped = skipped

    @property
    def commands(self) -> tuple[str, ...]:
        return tuple(command for _category, command in self.selected)

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(sorted({category for category, _command in self.selected}))


def usable_command(command: str) -> bool:
    """Reject only obviously interactive or empty catalog entries."""
    if not command or command.casefold() in _BARE_LAUNCHERS:
        return False
    # The profile currently emits bounded command strings.  These operators
    # would make a catalog entry execute an unrelated command, so they are
    # not turned into completion authority without an explicit criterion
    # supplied by the caller.
    return not any(token in command for token in _SHELL_OPERATORS)


def command_category(command: str) -> str:
    """The category one catalog command belongs to, or "" when unknown."""
    lowered = command.casefold()
    # Compileall is a project build/syntax proof even though its command
    # contains the word "tests". Classify it before generic token matching so
    # strong candidate verification has distinct evidence categories instead
    # of three indistinguishable test probes.
    if "compileall" in lowered or "py_compile" in lowered:
        return "build"
    for category in CATEGORY_ORDER:
        if any(token in lowered for token in CATEGORY_TOKENS[category]):
            return category
    return ""


def select_commands(
    catalog: Sequence[str],
    *,
    focused: frozenset[str] | set[str],
    max_criteria: int,
) -> CommandSelection:
    """Choose a bounded, stable set of probes from the catalog.

    One representative command per category is taken first, in strength
    order with focused categories ahead of the rest.  Remaining catalog
    variants are then appended in catalog order, which matters for
    multi-package projects, until the bound is reached.
    """
    focused_set = frozenset(focused)
    order = tuple(c for c in CATEGORY_ORDER if c in focused_set) + tuple(
        c for c in CATEGORY_ORDER if c not in focused_set
    )
    selected: list[tuple[str, str]] = []
    skipped: list[str] = []
    seen: set[str] = set()

    for category in order:
        for command in catalog:
            if command in seen:
                continue
            if command_category(command) != category:
                continue
            seen.add(command)
            if not usable_command(command):
                skipped.append(command)
                continue
            selected.append((category, command))
            break

    for command in catalog:
        if len(selected) >= max_criteria:
            break
        if command in seen:
            continue
        seen.add(command)
        if not usable_command(command):
            skipped.append(command)
            continue
        selected.append((command_category(command) or "project", command))

    return CommandSelection(tuple(selected), tuple(skipped))
