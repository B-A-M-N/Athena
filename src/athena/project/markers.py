"""Filename markers used to classify a project's source layout.

Split out of :mod:`athena.project.profile` at a real ownership boundary:
that module builds the profile; this module owns the vocabulary the profile is
read from -- which suffixes mean source, and which well-known filenames imply
a language or a package system.

Keeping the vocabulary in one place matters because a wrong extension here
silently changes what the planner will propose as a verification command. Both
tables are deliberately conservative: a file counts as source only when its
extension genuinely is that language, and the package-system markers are only
the files that are unambiguous evidence of a build system.
"""

from __future__ import annotations

__all__ = ["ENTRYPOINT_FILENAMES", "PROFILE_FILES", "SOURCE_EXTENSIONS"]

#: File suffixes that identify a programming language.
SOURCE_EXTENSIONS: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".rb": "Ruby",
    ".php": "PHP",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".cs": "C#",
    ".swift": "Swift",
    ".sh": "Shell",
    ".ps1": "PowerShell",
}

#: Filenames whose presence implies a language and/or package system.
PROFILE_FILES: dict[str, tuple[str, str]] = {
    "pyproject.toml": ("Python", "pyproject"),
    "setup.py": ("Python", "setuptools"),
    "requirements.txt": ("Python", "pip"),
    "package.json": ("JavaScript", "npm"),
    "pnpm-lock.yaml": ("JavaScript", "pnpm"),
    "yarn.lock": ("JavaScript", "yarn"),
    "package-lock.json": ("JavaScript", "npm"),
    "Cargo.toml": ("Rust", "cargo"),
    "Cargo.lock": ("Rust", "cargo"),
    "go.mod": ("Go", "go"),
    "go.sum": ("Go", "go"),
    "pom.xml": ("Java", "maven"),
    "build.gradle": ("Java", "gradle"),
    "Gemfile": ("Ruby", "bundler"),
    "composer.json": ("PHP", "composer"),
}

#: Conventional program entry files, across the languages we recognise.
ENTRYPOINT_FILENAMES: frozenset[str] = frozenset(
    {
        "main.py",
        "__main__.py",
        "app.py",
        "manage.py",
        "main.go",
        "main.rs",
        "index.js",
        "index.ts",
    }
)
