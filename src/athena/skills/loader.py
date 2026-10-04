"""Skill discovery and parsing (BUILDSPEC 67, SPEC 25).

Discovers portable ``SKILL.md`` conventions from bundled, project, and user
search paths, parses YAML front-matter defensively, and produces validated
:class:`Skill` objects. Skill files are untrusted input: parse errors are
skipped and reported, never fatal (BHV-106).

Precedence for a duplicated name+version (highest wins):
    project > user > bundled
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any, Iterable, Iterator

from athena.protocol.messages import Provenance, SourceType, TrustClass
from athena.skills.discovery import (
    SCOPE_ORDER as _SCOPE_ORDER,
    iter_skill_roots as _iter_skill_roots,
    scope_for as _scope_for,
    skill_filename as _skill_filename,
)
from athena.skills.frontmatter import (
    FRONTMATTER_RE as _FRONTMATTER_RE,
    int_version as _int_version,
    json_safe as _json_safe,
    parse_frontmatter_minimal as _parse_frontmatter_minimal,
    trust_from as _trust_from,
    triggers_from as _triggers_from,
)
from athena.skills.models import Skill
from athena.skills.validator import SkillValidator

try:  # pyyaml is optional; degrade to a minimal front-matter parser.
    import yaml as _yaml

    def _safe_load_frontmatter(text: str) -> dict | None:
        try:
            loaded = _yaml.safe_load(text)
        except Exception:
            return None
        return loaded if isinstance(loaded, dict) else None

except Exception:  # pragma: no cover - exercised only when pyyaml is absent.
    _yaml = None

    def _safe_load_frontmatter(text: str) -> dict | None:
        return _parse_frontmatter_minimal(text)


logger = logging.getLogger(__name__)


def _content_hash(skill: Skill) -> str:
    payload = "\x00".join(
        (
            skill.name,
            skill.description,
            *skill.triggers,
            skill.body,
            skill.scope,
        )
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SkillLoader:
    """Discovers, parses, dedupes, and validates skills from search paths.

    ``project_dir`` / ``user_dir`` / ``bundled_dir`` and ``search_paths`` are
    directory trees, each expected to contain ``SKILL.md`` (or ``skill.md``)
    files (recursively). Higher-precedence roots shadow lower for equal
    name+version.
    """

    def __init__(
        self,
        *,
        search_paths: Iterable[str | Path] = (),
        bundled_dir: str | Path | None = None,
        project_dir: str | Path | None = None,
        user_dir: str | Path | None = None,
        validator: SkillValidator | None = None,
    ) -> None:
        self._validator = validator or SkillValidator()
        roots: list[tuple[int, Path, str]] = []
        for scope, cfg in (
            ("project", project_dir),
            ("user", user_dir),
            ("bundled", bundled_dir),
        ):
            if cfg is not None:
                roots.append((_SCOPE_ORDER[scope], Path(cfg), scope))
        for i, p in enumerate(search_paths or ()):
            pp = Path(p)
            scope = _scope_for(pp, project_dir, user_dir, bundled_dir)
            roots.append((i + 100, pp, scope))
        roots.sort(key=lambda t: t[0], reverse=True)
        self._roots: list[tuple[int, Path, str]] = roots
        self._skills: list[Skill] = []
        self.errors: list[str] = []
        self._loaded = False
        self._revision: tuple[tuple[str, int, int, int], ...] | None = None
        self._generation = 0

    @property
    def generation(self) -> int:
        """Monotonic revision for consumers caching skill selection."""
        return self._generation

    def invalidate(self) -> None:
        """Invalidate the parsed snapshot after an out-of-band skill change."""
        self._loaded = False
        self._revision = None

    def _load_snapshot(self, discovered: tuple[tuple[int, Path, str, Any], ...]) -> list[Skill]:
        """Build one parsed/validated snapshot from a discovery tuple."""
        seen: dict[tuple[str, int], Skill] = {}
        ranked: dict[tuple[str, int], int] = {}
        self.errors = []
        for rank, path, scope, _stat in discovered:
            parsed = self.parse_skill_file(path, scope=scope)
            if parsed is None:
                continue
            key = (parsed.name, parsed.version)
            if key in seen and rank <= ranked[key]:
                continue
            seen[key] = parsed
            ranked[key] = rank
        loaded: list[Skill] = []
        for skill in seen.values():
            result = self._validator.validate(skill)
            if not result.ok:
                self._record_error(
                    f"{skill.path or skill.name}: invalid ({'; '.join(result.errors)})"
                )
                continue
            loaded.append(skill)
        return loaded

    def _discovery_snapshot(self) -> tuple[tuple[int, Path, str, Any], ...]:
        return tuple(self._discovered_files())

    @staticmethod
    def _content_identity(skill: Skill) -> tuple[str, str, tuple[str, ...], str, str]:
        return (
            skill.name,
            skill.description,
            skill.triggers,
            skill.body,
            skill.scope,
        )

    def refresh(self) -> tuple[list[Skill], list[dict[str, object]]]:
        """Re-read file-backed skills and report unchanged-version conflicts.

        Refreshing is deliberately an explicit snapshot operation. A caller
        receives the new parsed skills and can reconcile them into durable
        lifecycle state; already-compiled task context is not mutated in
        place. A changed body/description/trigger set with the same declared
        ``(name, version)`` is reported instead of silently replacing the
        content of an apparently stable version.
        """
        discovered = self._discovery_snapshot()
        revision = tuple(
            (
                str(path),
                int(stat.st_mtime_ns),
                int(stat.st_size),
                int(getattr(stat, "st_ino", 0)),
            )
            for _rank, path, _scope, stat in discovered
        )
        previous = {(skill.name, skill.version): skill for skill in self._skills}
        loaded = self._load_snapshot(discovered)
        current = {(skill.name, skill.version): skill for skill in loaded}
        conflicts: list[dict[str, object]] = []
        for key, old_skill in previous.items():
            new_skill = current.get(key)
            if new_skill is None or self._content_identity(old_skill) == self._content_identity(
                new_skill
            ):
                continue
            conflicts.append(
                {
                    "name": key[0],
                    "version": key[1],
                    "reason": "unchanged_version_content_changed",
                    "previous_content_hash": _content_hash(old_skill),
                    "current_content_hash": _content_hash(new_skill),
                }
            )
        self._skills = loaded
        self._loaded = True
        self._revision = revision
        self._generation += 1
        return list(loaded), conflicts

    async def load(self) -> list[Skill]:
        """Parse all skills, deduped by (name, version)."""
        discovered = self._discovery_snapshot()
        revision = tuple(
            (
                str(path),
                int(stat.st_mtime_ns),
                int(stat.st_size),
                int(getattr(stat, "st_ino", 0)),
            )
            for _rank, path, _scope, stat in discovered
        )
        if self._loaded and revision == self._revision:
            return list(self._skills)

        loaded = self._load_snapshot(discovered)
        self._skills = loaded
        self._loaded = True
        self._revision = revision
        self._generation += 1
        return list(self._skills)

    async def load_active(self) -> list[Skill]:
        """Enabled, validated skills for context injection (progressive disclosure)."""
        return [s for s in await self.load() if s.enabled]

    def _parse_root(self, root: Path, scope: str) -> Iterator[Skill]:
        for skill_root in _iter_skill_roots(root):
            skill = self.parse_skill_file(skill_root / _skill_filename(skill_root), scope=scope)
            if skill is not None:
                yield skill

    def _discovered_files(self):
        for rank, root, scope in self._roots:
            for skill_root in _iter_skill_roots(root):
                path = skill_root / _skill_filename(skill_root)
                try:
                    stat = path.stat()
                except OSError:
                    continue
                yield rank, path, scope, stat

    def parse_skill_file(
        self,
        path: Path,
        *,
        scope: str = "user",
        trust: TrustClass | None = None,
    ) -> Skill | None:
        """Parse + validate a single ``SKILL.md`` file, or None on failure."""
        text = _read_text(path)
        if text is None:
            self._record_error(f"{path}: unreadable")
            return None
        match = _FRONTMATTER_RE.match(text)
        body_start = match.end() if match else 0
        raw = _safe_load_frontmatter(match.group(1)) if match else None
        if raw is None:
            raw = {}
        body = text[body_start:].strip()
        if not body:
            self._record_error(f"{path}: empty body")
            return None

        name = str(raw.get("name") or path.parent.name or "").strip()
        description = str(raw.get("description") or "").strip()
        triggers = _triggers_from(raw.get("triggers") or raw.get("keywords"))
        scope_meta = str(raw.get("scope") or scope or "user").strip()
        version = _int_version(raw.get("version"), 1)
        trust_class = _trust_from(raw, scope_meta, trust)

        meta = _json_safe(raw.get("metadata"))
        ath = _json_safe(meta.get("athena"))
        if ath.get("version") is not None:
            version = _int_version(ath["version"], version)
        if ath.get("trust"):
            try:
                trust_class = TrustClass(str(ath["trust"]).lower())
            except ValueError:
                pass
        if ath.get("scope"):
            scope_meta = str(ath["scope"])

        provenance = Provenance(
            source_type=SourceType.SKILL,
            source_id=str(path.resolve()),
            trust=trust_class,
            scope=scope_meta,
        )
        skill = Skill(
            id=str(path.resolve()),
            name=name or "",
            description=description or "",
            body=body,
            triggers=triggers,
            scope=scope_meta,
            trust=trust_class,
            version=version,
            path=str(path.resolve()),
            source=provenance,
            enabled=True,
            metadata={"athena": ath} if ath else {},
        )
        result = self._validator.validate(skill)
        if not result.ok:
            self._record_error(f"{path}: invalid skill ({'; '.join(result.errors)})")
            return None
        return skill

    def _record_error(self, message: str) -> None:
        logger.warning("skill loader: %s", message)
        self.errors.append(message)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return None


__all__ = ["SkillLoader"]
