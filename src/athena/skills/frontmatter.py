"""Portable ``SKILL.md`` front-matter parsing and field coercion.

Split out of :class:`~athena.skills.loader.SkillLoader` at a real ownership
boundary: the loader owns file discovery, refresh, and lifecycle; this module
owns turning one file's front matter into validated skill fields.

Two properties matter and are preserved here:

* **A minimal fallback parser exists.** Environments without pyyaml still get
  the portable ``key: value`` contract rather than silently losing every
  skill's name and description.
* **Coercion never invents authority.** An unparseable trust value falls back
  to the scope's default rather than being trusted, and a non-integer version
  falls back rather than defaulting to something permissive.
"""

from __future__ import annotations

import json
import re

from athena.protocol.messages import TrustClass

__all__ = [
    "FRONTMATTER_RE",
    "int_version",
    "json_safe",
    "parse_frontmatter_minimal",
    "trust_from",
    "triggers_from",
]

FRONTMATTER_RE = re.compile(r"\A\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n", re.DOTALL)

#: Default trust per declared scope when the file does not state one.
DEFAULT_SCOPE_TRUST: dict[str, TrustClass] = {
    "bundled": TrustClass.AUTHORITY,
    "project": TrustClass.CONFIGURED_INSTRUCTION,
    "user": TrustClass.USER_CONTENT,
}


def parse_frontmatter_minimal(text: str) -> dict | None:
    """Fallback front-matter parser for environments without pyyaml.

    Accepts either the full text (with ``---`` delimiters) or just the inner
    front-matter content between the delimiters.
    """
    match = FRONTMATTER_RE.match(text)
    inner = match.group(1) if match else text
    result: dict = {}
    for line in inner.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        result[key.strip()] = value.strip().strip("'\"")
    return result


def triggers_from(raw: object) -> tuple[str, ...]:
    """Accept either a comma-separated string or a list of triggers."""
    if isinstance(raw, str):
        return tuple(p.strip() for p in raw.split(",") if p.strip())
    if isinstance(raw, (list, tuple)):
        return tuple(str(i).strip() for i in raw if str(i).strip())
    return ()


def int_version(raw: object, fallback: int = 1) -> int:
    """Coerce a declared version, never defaulting to something permissive."""
    if isinstance(raw, bool):
        return fallback
    if isinstance(raw, int):
        return max(1, raw)
    if isinstance(raw, str) and raw.isdigit():
        return max(1, int(raw))
    return fallback


def trust_from(meta: dict, scope: str, explicit: TrustClass | None) -> TrustClass:
    """Resolve declared trust, falling back to the scope default."""
    if explicit is not None:
        return explicit
    trust_raw = (meta.get("trust") or "").lower()
    if trust_raw:
        try:
            return TrustClass(trust_raw)
        except ValueError:
            pass
    return DEFAULT_SCOPE_TRUST.get(scope, TrustClass.USER_CONTENT)


def json_safe(raw: object) -> dict:
    """Coerce a metadata block to a JSON-round-trippable dict."""
    try:
        return json.loads(json.dumps(raw or {}))
    except Exception:
        return {}
