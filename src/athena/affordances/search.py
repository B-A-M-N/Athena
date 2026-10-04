"""Read-only capability search and ranking projection."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from athena.affordances.discovery import (
    AUTOMATIC_DISCLOSURE,
    EXPLICIT_REFLECTION_SEARCH,
    capability_search_tokens,
    capability_synonyms,
)
from athena.affordances.models import GeneratedCapability
from athena.affordances.optimizer import AffordanceOptimizer
from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.tasks import WorkspaceSpec

__all__ = ["CapabilitySearch"]


_MAX_REPRESENTATIVE_ROWS = 8
_REPRESENTATIVE_MAX_TOKEN_LENGTH = 128


def _dependency_tokens(dependencies: Sequence[Any]) -> frozenset[str]:
    """Normalize dependency requirements without indexing dataclass reprs."""
    values: list[Any] = []
    for dep in dependencies:
        if isinstance(dep, str):
            values.append(dep)
        elif isinstance(dep, Mapping):
            values.extend((dep.get("name"), dep.get("manager"), dep.get("version")))
        else:
            values.extend(
                (
                    getattr(dep, "name", None),
                    getattr(dep, "manager", None),
                    getattr(dep, "version", None),
                )
            )
    return capability_search_tokens(value for value in values if value)


def _representative_input_tokens(value: Any) -> frozenset[str]:
    """Index field names and bounded enum-like scalar values only.

    Generated records represent representative inputs as either a mapping or
    a sequence of mappings.  Arbitrary payload strings are excluded because
    they may contain secrets or high-entropy garbage.
    """
    rows: tuple[Mapping[Any, Any], ...]
    if isinstance(value, Mapping):
        rows = (value,)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        rows = tuple(item for item in value[:_MAX_REPRESENTATIVE_ROWS] if isinstance(item, Mapping))
    else:
        return frozenset()

    def _scalar_token(item: Any) -> str | None:
        if not isinstance(item, str):
            return None
        token = item.strip()
        if not token or len(token) > _REPRESENTATIVE_MAX_TOKEN_LENGTH:
            return None
        # Accept only identifier/enum-like values; do not tokenize prose,
        # paths with arbitrary contents, or potentially secret payloads.
        import re

        return token if re.fullmatch(r"[A-Za-z0-9_.:-]+", token) else None

    tokens: set[str] = set()
    for row in rows:
        for key, scalar in row.items():
            if isinstance(key, str) and key.strip():
                tokens.add(key.strip())
            value_token = _scalar_token(scalar)
            if value_token is not None:
                tokens.add(value_token)
    return frozenset(tokens)


class CapabilitySearch:
    """Rank visible capabilities without owning inventory or authorization."""

    def __init__(
        self,
        *,
        records: Callable[[], Mapping[str, GeneratedCapability]],
        list_descriptors: Callable[..., list[CapabilityDescriptor]],
        prerequisite_status: Callable[..., tuple[bool, bool]],
        optimizer: AffordanceOptimizer,
    ) -> None:
        self._records = records
        self._list_descriptors = list_descriptors
        self._prerequisite_status = prerequisite_status
        self._optimizer = optimizer

    def search(
        self,
        query: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        limit: int = 12,
        workspace: WorkspaceSpec | None = None,
        mode: str = AUTOMATIC_DISCLOSURE,
    ) -> list[dict[str, Any]]:
        explicit = mode == EXPLICIT_REFLECTION_SEARCH
        terms = capability_search_tokens(query, include_weak=explicit)
        records = self._records()
        ranked: list[tuple[float, dict[str, Any]]] = []
        for descriptor in self._list_descriptors(
            task_id=task_id, project_id=project_id, user_id=user_id
        ):
            capability_id = capability_search_tokens(descriptor.id)
            descriptor_tags = capability_search_tokens(descriptor.tags)
            record = records.get(descriptor.id)
            record_name = capability_search_tokens(getattr(record, "name", ""))
            record_terms = capability_search_tokens(getattr(record, "description", ""))
            aliases = frozenset().union(
                *(capability_synonyms(part) for part in descriptor.id.casefold().split("."))
            )
            description = capability_search_tokens(descriptor.description, include_weak=explicit)

            # Expanded deterministic index (item 10): operation names,
            # input/output property names, resource classes, effects, and
            # declared prerequisites are all searchable vocabulary.
            schema = descriptor.input_schema or {}
            schema_props = schema.get("properties") if isinstance(schema, dict) else None
            property_names = capability_search_tokens(
                list((schema_props or {}).keys()) if isinstance(schema_props, dict) else ()
            )
            output_schema = descriptor.output_schema or {}
            output_props = (
                output_schema.get("properties") if isinstance(output_schema, dict) else None
            )
            output_property_names = capability_search_tokens(
                list((output_props or {}).keys()) if isinstance(output_props, dict) else ()
            )
            operation_names = capability_search_tokens(
                list(schema_props.get("operation", {}).get("enum", []) or [])
                if isinstance(schema_props, dict)
                and isinstance(schema_props.get("operation"), dict)
                else []
            )
            resource_tokens = capability_search_tokens(
                [resource.value for resource in descriptor.resolve_resources()]
            )
            effect_tokens = capability_search_tokens(
                [effect.value for effect in descriptor.effects]
            )
            # Generated-capability prerequisites and bounded representative
            # input keys are searchable vocabulary (audit item 13).
            required_cap_tokens = capability_search_tokens(
                tuple(getattr(record, "required_capabilities", ()) or ())
            )
            required_dep_tokens = _dependency_tokens(
                tuple(getattr(record, "required_dependencies", ()) or ())
            )
            representative_tokens = (
                _representative_input_tokens(
                    (getattr(record, "proof_record", None) or {}).get("representative_inputs")
                )
                if record is not None
                else frozenset()
            )
            # High-signal structural evidence can stand alone in automatic
            # disclosure.  Generic resource/effect vocabulary is low-signal:
            # it supplements a strong hit but must not fill the disclosure
            # budget on its own.
            high_signal_index = (
                property_names
                | output_property_names
                | operation_names
                | required_cap_tokens
                | required_dep_tokens
                | representative_tokens
            )
            low_signal_index = resource_tokens | effect_tokens

            identity_hits = terms & (capability_id | record_name)
            tag_hits = terms & descriptor_tags
            alias_hits = terms & aliases
            description_hits = terms & (description | record_terms)
            high_hits = terms & high_signal_index
            low_hits = terms & low_signal_index
            structural_hits = high_hits | low_hits
            # Descriptor prose is a weak signal under automatic disclosure:
            # it can supplement a strong identity/tag/synonym hit, or stand
            # alone only when two meaningful words agree.
            strong_hits = identity_hits | tag_hits | alias_hits | high_hits
            if explicit:
                # Explicit search may treat any structural evidence,
                # including generic resource/effect tokens, as strong.
                strong_hits = strong_hits | low_hits
                if not (strong_hits or description_hits):
                    continue
            else:
                # Automatic disclosure: high-signal structural evidence or a
                # double prose match is required.  Low-signal resource/effect
                # tokens only supplement an already-strong hit; they cannot
                # stand alone and consume the disclosure budget.
                if not strong_hits and len(description_hits) < 2:
                    continue
            partial_hits = {
                term
                for term in terms
                if len(term) >= 6
                and any(
                    candidate != term and len(candidate) >= 6 and candidate.startswith(term)
                    for candidate in capability_id | descriptor_tags | aliases | description
                )
            }
            score = (
                len(identity_hits) * 12
                + len(tag_hits) * 10
                + len(alias_hits) * 8
                + len(structural_hits) * 4
                + len(description_hits) * 2
                + len(partial_hits)
            )
            if score <= 0:
                continue
            scope = record.scope.value if record is not None else "system"
            scope_bonus = {
                "task": 1.0,
                "project": 0.75,
                "user": 0.5,
                "system": 0.0,
            }.get(scope, 0.0)
            proof_bonus = 0.0
            if record is not None:
                proof_bonus = min(1.0, max(0.0, record.quality_score))
                proof_bonus += min(1.0, record.success_count / 10.0)
            dependency_available, environment_compatible = self._prerequisite_status(
                descriptor.id,
                task_id=task_id,
                project_id=project_id,
                user_id=user_id,
                workspace=workspace,
            )
            optimized_score, optimizer_metrics = self._optimizer.score(
                lexical=score + scope_bonus + proof_bonus,
                descriptor=descriptor,
                record=record,
                dependency_available=dependency_available,
                environment_compatible=environment_compatible,
            )
            ranked.append(
                (
                    optimized_score,
                    {
                        "id": descriptor.id,
                        "description": descriptor.description,
                        "origin": descriptor.origin.value,
                        "effects": sorted(effect.value for effect in descriptor.effects),
                        "output_schema": dict(descriptor.output_schema or {}),
                        "scope": scope,
                        "score": optimized_score,
                        "optimizer": optimizer_metrics,
                        "availability": descriptor.availability.value,
                        "tags": sorted(descriptor.tags),
                        "proof": dict(record.proof_record) if record is not None else {},
                        "validation_state": (record.validation_state if record is not None else ""),
                        **(
                            {"lifecycle_state": record.lifecycle_state}
                            if record is not None
                            else {}
                        ),
                    },
                )
            )
        ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
        return [item for _, item in ranked[: max(limit, 0)]]
