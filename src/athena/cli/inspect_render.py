"""Text rendering for the ``athena inspect`` command.

Split out of :mod:`athena.cli.inspect` at a real ownership boundary: that
module owns the command's control flow and data access; these functions own
turning one already-fetched facet into the lines a human reads.

They are pure and total on purpose. Each takes values the caller has already
fetched and prints; none of them fetch, retry, or decide anything. That keeps
them trivially testable and means a rendering change can never alter what the
command observed.

The formatting follows the command's purpose -- reconstructing *why* Athena
did something. A facet with no evidence says so explicitly rather than
printing a blank, because "no data" and "zero" are different facts to
someone reading a post-mortem.
"""

from __future__ import annotations

from typing import Any

from athena.cli import chat
from athena.protocol.events import Event

__all__ = [
    "inference_role",
    "render_budget",
    "render_capability_decisions",
    "render_events",
    "render_inference",
    "render_provider_recoveries",
    "render_result",
    "usage_from_record",
]

_SECTIONS = "—" * 60
def fmt(v: Any) -> str:
    if v is None:
        return "—"
    if hasattr(v, "value"):
        return str(v.value)
    return str(v)


def num(n: Any) -> str:
    return "" if n is None else str(n)



def render_provider_recoveries(rows: list[dict]) -> None:
    if not rows:
        return
    print()
    print(chat.bold("Provider outcome recovery"))
    print(_SECTIONS)
    for row in rows:
        print(
            f"  attempt   : {row.get('attempt_id')}  "
            f"{row.get('provider') or '?'}/{row.get('model') or '?'}"
        )
        print(f"  outcome   : {row.get('provider_outcome_status') or 'unknown'}")
        print(f"  liability : {'yes' if row.get('reservation_released_at') is None else 'no'}")
        if row.get("provider_outcome_note"):
            print(f"  note      : {row['provider_outcome_note']}")


def inference_role(record: dict) -> str:
    """Best-effort role for an inference record.

    The kernel stamps the policy role onto inference events and usage rows;
    records lacking one (older rows, task-less utility attempts) render as
    the router's default "primary" — honestly derivable, never invented.
    """
    for holder in (record.get("metadata") or {}, record):
        role = holder.get("role")
        if isinstance(role, str) and role:
            return role
    return "primary"


def usage_from_record(record: dict) -> str:
    """Render token/cost usage for an inference row, or a dash when absent."""
    metadata = record.get("metadata") or {}
    usage = metadata.get("usage") if isinstance(metadata, dict) else None
    if not isinstance(usage, dict):
        usage = {}
    in_tok = usage.get("input_tokens", record.get("input_tokens"))
    out_tok = usage.get("output_tokens", record.get("output_tokens"))
    cost = usage.get("cost_usd", record.get("cost_usd"))
    cost_known = usage.get("cost_known", cost is not None)
    if in_tok is None and out_tok is None and cost is None:
        return "—"
    shown_cost = cost if cost_known and cost is not None else "unknown"
    return (
        f"in={in_tok if in_tok is not None else 0} "
        f"out={out_tok if out_tok is not None else 0} cost={shown_cost}"
    )


def render_inference(events: list[Event], usage_records: list[dict]) -> None:
    """Render the INFERENCE section: which provider/model served each turn.

    Sources (durable only, no new event types):
      - ``ModelRequestStarted`` / ``ModelResponseCompleted`` / ``ModelRequestFailed``
        events carrying provider/model per inference subturn;
      - ``provider_usage`` rows (one per attempt, with tokens/cost when the
        attempt completed).
    A record is emitted for each event; usage rows that had no matching event
    (e.g. failed attempts recorded only in the usage store) are appended.
    """
    print()
    print(chat.bold("Inference"))
    print(_SECTIONS)
    _INFERENCE_EVENT_TYPES = (
        "ModelRequestStarted",
        "ModelResponseCompleted",
        "ModelRequestFailed",
    )
    lines: list[str] = []
    seen_event_attempts: set[str] = set()
    for ev in events:
        etype = getattr(ev, "type", None)
        if etype not in _INFERENCE_EVENT_TYPES:
            continue
        payload = getattr(ev, "payload", None) or {}
        provider = payload.get("provider")
        model = payload.get("model")
        if not provider and not model:
            continue  # not an inference subturn record
        call_id = getattr(ev, "id", None) or f"seq:{getattr(ev, 'sequence', '?')}"
        state = {
            "ModelRequestStarted": "start",
            "ModelResponseCompleted": "completed",
            "ModelRequestFailed": "failed",
        }[etype]
        profile = payload.get("provider_profile_id")
        profile_str = f" profile={profile}" if profile else ""
        lines.append(
            f"  {call_id}  role={inference_role(dict(payload))}  "
            f"{provider or '?'}/{model or '?'}  {state}{profile_str}"
        )
        if provider and model:
            seen_event_attempts.add(f"{provider}|{model}")
    # Usage-store rows: attempt-level records (they can include attempts whose
    # events were not retained). Skip the primary (provider, model) pairs the
    # events already covered so the section is not doubled.
    usage_extra: list[str] = []
    for row in usage_records:
        provider = row.get("provider")
        model = row.get("model")
        if provider and model and f"{provider}|{model}" in seen_event_attempts:
            continue
        uid = row.get("id") or "?"
        started = row.get("started_at")
        usage_extra.append(
            f"  {uid}  role={inference_role(row)}  "
            f"{provider or '?'}/{model or '?'}  recorded  usage={usage_from_record(row)}"
            + (f"  at={started}" if started else "")
        )
    if not lines and not usage_extra:
        print("  <no inference records>")
        return
    for line in lines:
        print(line)
    for line in usage_extra:
        print(line)


async def render_budget(task: Any, result: Any = None) -> None:
    budget = getattr(task, "resource_budget", None) or getattr(task, "budget", None)
    usage = None
    if result is not None:
        usage = getattr(result, "usage", None)
    if budget is None and usage is None:
        return
    print()
    print(chat.bold("Budget & Usage"))
    print(_SECTIONS)
    if budget is not None:
        for attr, label in (
            ("max_agent_iterations", "max_iterations"),
            ("max_input_tokens", "max_input_tokens"),
            ("max_output_tokens", "max_output_tokens"),
            ("max_cost_usd", "max_cost_usd"),
            ("max_wall_time", "max_wall_time"),
        ):
            val = getattr(budget, attr, None)
            if val is not None:
                print(f"  {label:<15}: {fmt(val)}")
    if usage is not None:
        for attr, label in (
            ("input_tokens", "in_tokens"),
            ("output_tokens", "out_tokens"),
            ("model_calls", "model_calls"),
            ("cost_usd", "cost_usd"),
            ("duration_ms", "duration_ms"),
            ("executions", "executions"),
            ("mutations", "mutations"),
        ):
            val = getattr(usage, attr, None)
            print(f"  {label:<15}: {fmt(val)}")
    else:
        print("  usage: <not available>")


def render_result(result: Any, task_id: str) -> None:
    print()
    print(chat.bold("Result"))
    print(_SECTIONS)
    if result is None:
        print("  <no result>")
        return
    status = getattr(result, "status", None)
    print(f"  status    : {fmt(status)}")
    summary = getattr(result, "summary", "") or ""
    if summary:
        print(f"  summary   : {summary}")
    for art in getattr(result, "artifacts", ()) or ():
        print(f"  artifact  : {fmt(getattr(art, 'uri', art))}")
    for mut in getattr(result, "mutations", ()) or ():
        print(
            f"  mutation  : {fmt(getattr(mut, 'resource', mut))} ({fmt(getattr(mut, 'operation', ''))})"
        )
    for un in getattr(result, "unresolved", ()) or ():
        print(f"  unresolved: {un}")
    evidence = getattr(result, "evidence", ()) or ()
    if evidence:
        print(f"  evidence  : {len(evidence)} item(s)")
    # render_result_summary summary line
    more = chat.render_summary(result)
    if more:
        print()
        for line in more.splitlines():
            print(f"  {line}")


def render_events(events: list[Event]) -> None:
    print()
    print(chat.bold("Timeline"))
    print(_SECTIONS)
    if not events:
        print("  <no events>")
        return
    for ev in events:
        ts = getattr(ev, "timestamp", None)
        etype = getattr(ev, "type", "?")
        payload = getattr(ev, "payload", None) or {}
        time_str = ts.isoformat() if ts is not None else "?"
        line = f"  [{time_str}] {etype}"
        extra = ""
        if etype == "ModelDelta":
            extra = (payload.get("text", "") or "").replace("\n", " ")
            extra = extra[:100]
        elif etype == "CapabilityCall":
            cap = payload.get("capability_id", payload.get("capability", ""))
            extra = f"{cap}"
        elif etype == "CapabilityResult":
            cap = payload.get("capability_id", payload.get("capability", ""))
            ok = payload.get("ok", True)
            extra = f"{cap} ok={ok}"
        elif etype.startswith("TaskState") or etype == "TaskStateChanged":
            extra = f"{payload.get('status', '')}"
        if extra:
            line += f"  {chat.dim(extra)}"
        print(line)


def render_capability_decisions(events: list[Event], *, verbose: bool) -> None:
    decisions = [event for event in events if event.type == "CapabilityDecision"]
    if not decisions:
        return
    print()
    print(chat.bold("Capability decisions"))
    print(_SECTIONS)
    latest = dict(decisions[-1].payload or {})
    for record in list(latest.get("decisions") or ())[-32:]:
        capability_id = str(record.get("capability_id") or "?")
        disposition = str(record.get("disposition") or "unknown")
        reason = str(record.get("reason") or "")
        print(f"  {capability_id}: {disposition} — {reason}")
        if verbose:
            evidence = record.get("evidence") or ()
            if evidence:
                print(f"    evidence: {', '.join(str(item) for item in evidence)}")
    for gap in list(latest.get("gaps") or ())[-16:]:
        print(
            f"  {gap.get('required_capability') or '?'}: Missing — "
            f"{gap.get('reason') or 'observed capability gap'}"
        )
    for event in events:
        if event.type != "AffordanceGapDetected":
            continue
        payload = event.payload or {}
        print(
            f"  {payload.get('missing_affordance') or '?'}: Missing — "
            f"{payload.get('route') or 'affordance gap'}"
        )
