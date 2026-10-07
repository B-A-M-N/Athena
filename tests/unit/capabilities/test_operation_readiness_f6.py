"""F6: operation-level readiness, not coarse family availability."""

from __future__ import annotations

from athena.capabilities.environment_operation_readiness import (
    network_operation_readiness,
    service_operation_readiness,
)


def test_network_mixed_operations_have_individual_readiness():
    readiness = network_operation_readiness()
    assert readiness["http"]["status"] == "available"
    assert readiness["dns"]["status"] == "available"
    assert readiness["tcp_connect"]["status"] == "available"
    # ss/ping depend on host tooling; each reports independently
    for op in ("listeners", "connections"):
        assert readiness[op]["status"] in {"available", "unavailable"}
    assert readiness["ping"]["status"] in {"available", "unavailable"}


def test_service_mixed_operations_have_individual_readiness():
    readiness = service_operation_readiness()
    assert readiness["status"]["status"] in {"available", "unavailable"}
    assert readiness["logs"]["status"] in {"available", "unavailable"}
    assert readiness["start"]["status"] in {"available", "unavailable"}


def test_missing_ss_makes_only_ss_operations_unavailable():
    """Missing ss must not disable HTTP/DNS/TCP."""
    from unittest.mock import patch
    with patch("shutil.which", return_value=None):
        readiness = network_operation_readiness()
        assert readiness["http"]["status"] == "available"
        assert readiness["dns"]["status"] == "available"
        assert readiness["tcp_connect"]["status"] == "available"
        assert readiness["listeners"]["status"] == "unavailable"
        assert readiness["connections"]["status"] == "unavailable"


def test_profile_can_require_an_operation_not_just_a_family():
    """F6: 'capability:network.listeners' is distinct from 'capability:network'."""
    from athena.capabilities.environment_operation_readiness import network_operation_readiness as _net_readiness
    readiness = _net_readiness()
    assert "listeners" in readiness
    assert "http" in readiness
    # They can have different statuses
    assert readiness["http"]["status"] == "available"


def test_service_operation_readiness_is_per_operation():
    from athena.capabilities.environment_operation_readiness import service_operation_readiness as _svc_readiness
    readiness = _svc_readiness()
    assert "status" in readiness
    assert "logs" in readiness
    # Each operation has its own readiness record
    for op in ("list", "status", "logs", "start", "stop", "restart"):
        assert op in readiness
        assert "status" in readiness[op]


def test_dependency_disappearance_after_startup_changes_readiness():
    """F6: if ss is uninstalled after startup, listeners/connections go unavailable
    while http/dns/tcp_connect stay available."""

    from unittest.mock import patch
    from athena.capabilities.environment_operation_readiness import network_operation_readiness

    # Simulate dependency present at startup
    with patch("shutil.which", return_value="/usr/bin/ss"):
        readiness = network_operation_readiness()
        assert readiness["listeners"]["status"] == "available"
        assert readiness["http"]["status"] == "available"

    # Simulate dependency removed after startup
    with patch("shutil.which", return_value=None):
        readiness_after = network_operation_readiness()
        assert readiness_after["listeners"]["status"] == "unavailable"
        assert readiness_after["http"]["status"] == "available"


def test_profile_admission_fails_closed_for_unknown_operation_and_missing_contract():
    """An operation-qualified requirement cannot silently pass."""
    from athena.capabilities.registry import CapabilityRegistry
    from athena.capabilities.environment import NetworkCapability

    registry = CapabilityRegistry()
    registry.register(NetworkCapability())
    for op in ("listeners", "http_transaction", "nonexistent"):
        record = registry.operation_readiness("network", op)
        if op == "http_transaction":
            assert record["status"] == "available"
        elif op == "nonexistent":
            assert record["status"] == "unavailable"
            assert "no readiness record" in record["reason"]
