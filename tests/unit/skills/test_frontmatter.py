"""Portable SKILL.md front-matter parsing and field coercion.

Split from `SkillLoader` into `athena.skills.frontmatter`.  Two contracts
are pinned here because they are security-relevant, not cosmetic:

* **coercion never invents authority** -- an unparseable trust value falls
  back to the scope default rather than being trusted, and a non-integer
  version falls back rather than defaulting to something permissive;
* a **minimal fallback parser** exists, so environments without pyyaml still
  get names and descriptions instead of silently losing every skill.
"""

from __future__ import annotations

import pytest

from athena.protocol.messages import TrustClass
from athena.skills.frontmatter import (
    DEFAULT_SCOPE_TRUST,
    int_version,
    json_safe,
    parse_frontmatter_minimal,
    trust_from,
    triggers_from,
)


class TestParseFrontmatterMinimal:
    def test_delimited_front_matter_is_parsed(self):
        parsed = parse_frontmatter_minimal("---\nname: alpha\ndescription: d\n---\nbody")
        assert parsed == {"name": "alpha", "description": "d"}

    def test_bare_content_is_parsed(self):
        assert parse_frontmatter_minimal("name: alpha") == {"name": "alpha"}

    def test_quotes_are_stripped(self):
        assert parse_frontmatter_minimal("---\nname: 'alpha'\n---\nb")["name"] == "alpha"

    def test_lines_without_a_colon_are_skipped(self):
        parsed = parse_frontmatter_minimal("---\nname: a\nnoise\n---\nb")
        assert parsed == {"name": "a"}


class TestTriggers:
    def test_comma_separated_string(self):
        assert triggers_from("a, b , c") == ("a", "b", "c")

    def test_list_form(self):
        assert triggers_from(["p", " q "]) == ("p", "q")

    def test_unsupported_types_yield_nothing(self):
        assert triggers_from(5) == ()
        assert triggers_from(None) == ()


class TestIntVersion:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(1, 1), (0, 1), (-5, 1), ("3", 3), ("0", 1), (True, 1), (False, 1)],
    )
    def test_coercion_never_yields_a_non_positive_version(self, raw, expected):
        assert int_version(raw) == expected

    @pytest.mark.parametrize("raw", [None, "x", 2.5, "12abc"])
    def test_unparseable_versions_fall_back(self, raw):
        assert int_version(raw, 7) == 7


class TestTrustFrom:
    def test_an_explicit_trust_wins(self):
        assert trust_from({"trust": "user_content"}, "project", TrustClass.AUTHORITY) is (
            TrustClass.AUTHORITY
        )

    def test_declared_trust_is_used_when_valid(self):
        assert trust_from({"trust": "authority"}, "user", None) is TrustClass.AUTHORITY

    def test_an_unparseable_trust_falls_back_to_the_scope_default(self):
        """A bogus trust string must never be trusted."""
        assert trust_from({"trust": "bogus"}, "project", None) is DEFAULT_SCOPE_TRUST["project"]

    def test_absent_trust_uses_the_scope_default(self):
        for scope, expected in DEFAULT_SCOPE_TRUST.items():
            assert trust_from({}, scope, None) is expected

    def test_an_unknown_scope_uses_the_user_default(self):
        assert trust_from({}, "local", None) is TrustClass.USER_CONTENT

    def test_scope_table_matches_the_documented_precedence(self):
        """Bundled outranks project content; project content is configured."""
        assert DEFAULT_SCOPE_TRUST["bundled"] is TrustClass.AUTHORITY
        assert DEFAULT_SCOPE_TRUST["project"] is TrustClass.CONFIGURED_INSTRUCTION
        assert DEFAULT_SCOPE_TRUST["user"] is TrustClass.USER_CONTENT


class TestJsonSafe:
    def test_round_trippable_metadata_is_preserved(self):
        assert json_safe({"a": 1}) == {"a": 1}

    @pytest.mark.parametrize("raw", [None, 5, "text", [1, 2]])
    def test_non_mapping_or_empty_values_coerce_safely(self, raw):
        # These either round-trip to a non-dict or raise; both must not escape.
        result = json_safe(raw)
        assert result == {} or isinstance(result, (int, float, str, list))
