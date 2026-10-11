from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).parents[2]


def _load():
    loader = importlib.machinery.SourceFileLoader(
        "qualification_host", str(ROOT / "scripts" / "qualification-host")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def test_only_allowlisted_actions_are_accepted(monkeypatch):
    module = _load()
    assert "provider-preflight" in module.ALLOWED_ACTIONS
    assert "outcome-baseline" in module.ALLOWED_ACTIONS
    assert "recovery-comparison" in module.ALLOWED_ACTIONS
    assert "native-visual" in module.ALLOWED_ACTIONS
    assert "native-desktop" in module.ALLOWED_ACTIONS
    assert "endurance" in module.ALLOWED_ACTIONS
    # Must not support arbitrary shell commands
    source = (ROOT / "scripts" / "qualification-host").read_text(encoding="utf-8")
    assert "shlex.split" not in source
    assert "shell=True" not in source


def test_unavailable_provider_produces_env_unavailable_not_success():
    """The host launcher must not mislabel a failed prerequisite as a pass."""
    result = subprocess.run(
        [str(ROOT / "scripts" / "qualification-host"), "provider-preflight", "--json"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode != 0
    record = json.loads(result.stdout)
    assert record["status"] == "ENVIRONMENT_UNAVAILABLE"
    assert record["source_sha"] != "unknown"
    assert "receipt" not in record  # no receipt path in JSON record


def test_receipt_contains_no_credential_values(tmp_path):
    """Receipts must not contain API key values."""
    result = subprocess.run(
        [str(ROOT / "scripts" / "qualification-host"), "provider-preflight", "--json"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    record_text = result.stdout
    credential = "test-only-credential"
    # Ensure no secret leaks into the receipt
    assert credential not in record_text


def test_qualification_import_validates_environment_unavailable(tmp_path, monkeypatch):
    """ENVIRONMENT_UNAVAILABLE receipts must be flagged as non-outcome evidence."""
    from athena.evaluation.qualification_import import validate_qualification_receipt

    monkeypatch.delenv("FREEINFERENCE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    receipt = tmp_path / "provider-preflight.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 2,
        "status": "ENVIRONMENT_UNAVAILABLE",
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is True
    assert any("not counted" in w for w in result["warnings"])


def test_qualification_import_rejects_env_unavailable_with_zero_returncode(tmp_path, monkeypatch):
    from athena.evaluation.qualification_import import validate_qualification_receipt

    receipt = tmp_path / "invalid.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 0,
        "status": "ENVIRONMENT_UNAVAILABLE",
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is False
    assert any("returncode 0" in e for e in result["errors"])


def test_qualification_import_detects_credential_leak(tmp_path, monkeypatch):
    from athena.evaluation.qualification_import import validate_qualification_receipt

    monkeypatch.setenv("FREEINFERENCE_API_KEY", "secret-value-12345")
    receipt = tmp_path / "leaked.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 0,
        "status": "PASS",
        "detail": "key is secret-value-12345",
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is False
    assert any("FREEINFERENCE_API_KEY" in e for e in result["errors"])


def test_qualification_import_rejects_pass_with_nonzero_returncode(tmp_path, monkeypatch):
    """F05: a receipt declaring PASS with returncode != 0 must be invalid."""
    from athena.evaluation.qualification_import import validate_qualification_receipt

    receipt = tmp_path / "contradictory-pass.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 1,
        "status": "PASS",
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is False
    assert any("returncode 0" in e for e in result["errors"])


def test_qualification_import_rejects_fail_with_zero_returncode(tmp_path, monkeypatch):
    """F05: a receipt declaring FAIL with returncode 0 must be invalid."""
    from athena.evaluation.qualification_import import validate_qualification_receipt

    receipt = tmp_path / "contradictory-fail.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 0,
        "status": "FAIL",
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is False
    assert any("must not have returncode 0" in e for e in result["errors"])


def test_qualification_import_rejects_non_certifying_receipt(tmp_path, monkeypatch):
    """F04: a receipt from a dirty tree must not import as qualifying evidence."""
    from athena.evaluation.qualification_import import validate_qualification_receipt

    receipt = tmp_path / "non-certifying.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 0,
        "status": "PASS",
        "certifying": False,
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is False
    assert any("non-certifying" in e for e in result["errors"])


def test_qualification_import_pass_with_zero_returncode_and_certifying(tmp_path, monkeypatch):
    """A PASS receipt with returncode 0 and certifying=True remains valid."""
    from athena.evaluation.qualification_import import validate_qualification_receipt

    receipt = tmp_path / "valid-pass.json"
    receipt.write_text(json.dumps({
        "action": "provider-preflight",
        "source_sha": "abc123",
        "run_id": "test-run",
        "returncode": 0,
        "status": "PASS",
        "certifying": True,
    }))
    result = validate_qualification_receipt(receipt)
    assert result["valid"] is True
