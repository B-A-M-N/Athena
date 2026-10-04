"""Capability policy intersection and coverage algebra.

Split out of :mod:`athena.protocol.tasks` at a real ownership boundary:
tasks.py owns the policy *shapes* every authority reads; this module owns how
two policies combine and when one subsumes another.

This is the narrowing algebra that makes delegation safe. When a task's policy
and a principal's policy both apply, the effective policy is their
intersection -- never a union and never a fallback. A permission present in
only one of them is *not* permitted, which is the entire reason intersection is
the operation rather than union.

Two sentinels carry the "these two policies share nothing" result. The
distinction from a merely empty policy matters: two policies with disjoint
allow sets are not the same as a policy that permits nothing, because the
first was narrowed by *conflict* while the second was never permissive. Both
sentinels are stripped again by ``capability_policy_covers`` so they cannot
leak into a computed effective policy.

``deny`` always wins. An effect denied by either side stays denied after the
intersection, so a narrow grant cannot widen a broad denial.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "CapabilityPolicy",
    "capability_id_permitted",
    "capability_policy_covers",
    "effective_capability_policy",
    "intersect_capability_policies",
    "intersect_unrestricted_sets",
    "policy_parts",
]

#: Sentinel for two policies whose capability sets do not intersect at all.
_NO_CAPABILITY_INTERSECTION = "__athena_no_capability_intersection__"
#: Sentinel for two policies whose effect sets do not intersect at all.
_NO_EFFECT_INTERSECTION = "__athena_no_effect_intersection__"


_NO_CAPABILITY_INTERSECTION = "__athena_no_capability_intersection__"


_NO_EFFECT_INTERSECTION = "__athena_no_effect_intersection__"


@dataclass(frozen=True)
class CapabilityPolicy:
    effects: frozenset[str] = frozenset()
    allow: tuple[str, ...] = ()
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()


def policy_parts(value: CapabilityPolicy | Mapping[str, Any] | None) -> CapabilityPolicy:
    if isinstance(value, CapabilityPolicy):
        return value
    if not isinstance(value, Mapping):
        return CapabilityPolicy()
    return CapabilityPolicy(
        effects=frozenset(str(item) for item in value.get("effects") or ()),
        allow=tuple(str(item) for item in value.get("allow") or ()),
        ask=tuple(str(item) for item in value.get("ask") or ()),
        deny=tuple(str(item) for item in value.get("deny") or ()),
    )


def effective_capability_policy(
    value: CapabilityPolicy | Mapping[str, Any] | None,
) -> CapabilityPolicy:
    """Return the canonical effective policy used by every authority check.

    Deny is applied once at the boundary so policy evaluation, delegation,
    scheduling, reflection, and intersection cannot each invent subtly
    different ALLOW/ASK semantics.
    """
    policy = policy_parts(value)
    denied = set(policy.deny)
    allow = set(policy.allow) - denied
    ask = set(policy.ask) - denied
    if "*" in denied:
        allow.clear()
        ask.clear()
    return CapabilityPolicy(
        effects=policy.effects,
        allow=tuple(sorted(allow)),
        ask=tuple(sorted(ask)),
        deny=tuple(sorted(denied)),
    )


def intersect_unrestricted_sets(left: set[str], right: set[str]) -> set[str]:
    """Intersect sets where an empty set is the protocol's universal value."""
    if not left:
        return set(right)
    if not right:
        return set(left)
    return left & right


def intersect_capability_policies(
    left: CapabilityPolicy | Mapping[str, Any] | None,
    right: CapabilityPolicy | Mapping[str, Any] | None,
) -> CapabilityPolicy:
    """Return the authority intersection without widening empty universals.

    ``allow``/``ask`` and ``effects`` use empty-as-universal semantics. ASK is
    retained whenever either side requires approval for a surviving capability;
    deny remains a hard union.
    """
    raw_left = policy_parts(left)
    raw_right = policy_parts(right)
    a = effective_capability_policy(left)
    b = effective_capability_policy(right)
    a_visible = set(a.allow) | set(a.ask)
    b_visible = set(b.allow) | set(b.ask)
    canceled_left_authority = bool(raw_left.allow or raw_left.ask) and not a_visible
    canceled_right_authority = bool(raw_right.allow or raw_right.ask) and not b_visible
    if canceled_left_authority or canceled_right_authority:
        visible = set()
    else:
        visible = intersect_unrestricted_sets(a_visible, b_visible)
    ask = (set(a.ask) | set(b.ask)) & visible
    allow = visible - ask
    deny = set(a.deny) | set(b.deny)
    allow -= deny
    ask -= deny
    if "*" in deny:
        allow.clear()
        ask.clear()
    if (
        not allow
        and not ask
        and (a_visible or b_visible or canceled_left_authority or canceled_right_authority)
    ):
        allow.add(_NO_CAPABILITY_INTERSECTION)
    effects = intersect_unrestricted_sets(set(a.effects), set(b.effects))
    if a.effects and b.effects and not effects:
        effects.add(_NO_EFFECT_INTERSECTION)
    return CapabilityPolicy(
        effects=frozenset(effects),
        allow=tuple(sorted(allow)),
        ask=tuple(sorted(ask)),
        deny=tuple(sorted(deny)),
    )


def capability_policy_covers(
    upper: CapabilityPolicy | Mapping[str, Any] | None,
    lower: CapabilityPolicy | Mapping[str, Any] | None,
) -> bool:
    """Return whether ``lower`` is contained by the ``upper`` ceiling."""
    raw_upper = policy_parts(upper)
    raw_lower = policy_parts(lower)
    a = effective_capability_policy(upper)
    b = effective_capability_policy(lower)
    upper_allow = set(a.allow)
    upper_ask = set(a.ask)
    lower_allow = set(b.allow)
    lower_ask = set(b.ask)
    lower_is_empty = (
        _NO_CAPABILITY_INTERSECTION in lower_allow or _NO_CAPABILITY_INTERSECTION in lower_ask
    )
    lower_allow.discard(_NO_CAPABILITY_INTERSECTION)
    lower_ask.discard(_NO_CAPABILITY_INTERSECTION)
    upper_visible = upper_allow | upper_ask
    lower_visible = lower_allow | lower_ask
    lower_is_empty = (
        lower_is_empty
        or "*" in b.deny
        or bool(raw_lower.allow or raw_lower.ask)
        and not lower_visible
    )
    upper_is_empty = (
        _NO_CAPABILITY_INTERSECTION in upper_allow
        or _NO_CAPABILITY_INTERSECTION in upper_ask
        or "*" in a.deny
        or bool(raw_upper.allow or raw_upper.ask)
        and not upper_visible
    )
    if upper_is_empty and not lower_is_empty:
        return False
    # Empty allow/ask is the protocol's unrestricted value.  Once a policy
    # names an allow/ask ceiling, preserve the distinction: ASK is weaker than
    # ALLOW for a caller, but it cannot cover a stored autonomous ALLOW.
    # A policy whose every positive rule is cancelled by deny represents the
    # empty authority set. It is narrower than any non-denying ceiling; the
    # absence of visible rules alone must not be confused with the protocol's
    # unrestricted empty policy.
    if upper_visible and not lower_visible and not lower_is_empty:
        return False
    if upper_visible and not lower_allow.issubset(upper_allow):
        return False
    if upper_visible and not lower_ask.issubset(upper_visible):
        return False
    if lower_visible & set(a.deny) or "*" in a.deny and lower_visible:
        return False
    if "*" in a.deny and "*" not in b.deny:
        return False
    if not upper_visible and not lower_visible and "*" in a.deny and "*" not in b.deny:
        return False
    if (
        not upper_visible
        and not lower_visible
        and "*" not in a.deny
        and "*" not in b.deny
        and not lower_is_empty
    ):
        if not set(a.deny).issubset(set(b.deny)):
            return False
    upper_effects = set(a.effects)
    lower_effects = set(b.effects)
    lower_effects_empty = _NO_EFFECT_INTERSECTION in lower_effects
    if lower_effects_empty:
        lower_effects = set()
    if _NO_EFFECT_INTERSECTION in upper_effects:
        return lower_effects_empty
    if (
        upper_effects
        and not lower_effects_empty
        and (not lower_effects or not lower_effects.issubset(upper_effects))
    ):
        return False
    return True


def capability_id_permitted(capability_id: str, policy: CapabilityPolicy | None) -> bool:
    """Return whether an id may enter a task's visible capability surface.

    This is the same fail-closed ID ceiling the dispatcher enforces at call
    time. Keeping the predicate beside the policy prevents context compilation
    from advertising capabilities that the execution boundary will reject.

    Semantics (P0): visible/callable = allow ∪ ask − deny. An ``ask`` entry
    is callable but carries a task-level forced approval; it must not be
    masked by the presence of an ``allow`` list. ``deny`` is a hard exclude
    that wins over both.
    """
    policy = effective_capability_policy(policy)
    if policy is None:
        return True
    if capability_id in policy.deny or "*" in policy.deny:
        return False
    if policy.allow or policy.ask:
        return capability_id in policy.allow or capability_id in policy.ask
    return True
