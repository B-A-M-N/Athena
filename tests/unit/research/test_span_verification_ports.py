"""Bounded span verification must receive ports, never the whole service.

Span verification is the verify-then-persist boundary: it reads an immutable
snapshot, proves the excerpt occurs there, and only then writes evidence.
Reaching through a service reference for the store, artifact store, or
verifier would make those implicit authority, so the boundary is pinned here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SPAN = Path("src/athena/research/span_verification.py")
SERVICE = Path("src/athena/research/service.py")

_PRIVATE = re.compile(r"\bservice\._|\bservice\.__")


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_span_verification_never_reaches_through_a_service_reference():
    """No `service._private` access may reappear in the mechanism."""
    assert _PRIVATE.search(SPAN.read_text(encoding="utf-8")) is None, (
        "span verification must use its explicit ports, not service internals"
    )


def test_span_verification_declares_its_port_protocol():
    """The mechanism states the capability surface it depends on."""
    classes = [n for n in ast.walk(_tree(SPAN)) if isinstance(n, ast.ClassDef)]
    assert any(node.name == "SpanVerificationPorts" for node in classes), (
        "the explicit port protocol must stay declared"
    )


def test_service_publishes_the_span_port_bundle():
    """The service composes the bundle; the mechanism does not."""
    service = SERVICE.read_text(encoding="utf-8")
    assert "def span_verification_ports(" in service, (
        "the service must expose the span verification ports"
    )
    # Annotations reference the protocol; only a real construction call
    # would make the mechanism a second composer of its own ports.
    constructed = [
        node
        for node in ast.walk(_tree(SPAN))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "SpanVerificationPorts"
    ]
    assert not constructed, "the mechanism must not construct its own port bundle"


def test_span_verification_is_verify_then_persist():
    """Verification must precede persistence in the source order.

    This is the substantive invariant the ports exist to protect: an excerpt
    that has not been proven to occur in the immutable snapshot must never
    reach the evidence store.
    """
    source = SPAN.read_text(encoding="utf-8")
    verify_index = source.index("await ports.verify_evidence(")
    persist_index = source.index("await ports.save_evidence(")
    assert verify_index < persist_index, "evidence must be verified before it is persisted"
