"""Canonical model inventory records assembled before routing decisions."""

from __future__ import annotations

from dataclasses import dataclass

from athena.protocol.models import ModelInfo
from athena.models.capacity_catalog import merge_known_capacity, merge_profile_capacity

__all__ = ["EffectiveModelDescriptor", "normalize_model"]


@dataclass(frozen=True)
class EffectiveModelDescriptor:
    """One model's effective metadata at the provider/model boundary."""

    info: ModelInfo
    provider_profile: object | None = None
    model_profile: object | None = None

    @property
    def provider(self) -> str:
        return self.info.provider

    @property
    def model(self) -> str:
        return self.info.id


def normalize_model(
    info: ModelInfo,
    *,
    provider_profile: object | None = None,
    model_profile: object | None = None,
) -> EffectiveModelDescriptor:
    """Merge profile-derived capacity into provider-discovered metadata.

    Provider discovery remains the source for declared capabilities. The
    capacity catalog fills missing limits for well-known models, then an
    explicit profile may fill the rest. Nothing ever overwrites discovered
    values. The resulting descriptor is the only record admission needs.
    """
    info = merge_known_capacity(info)  # AVI-R92-016-U2: declarative capacity
    info = merge_profile_capacity(info, model_profile)
    return EffectiveModelDescriptor(
        info=info,
        provider_profile=provider_profile,
        model_profile=model_profile,
    )
