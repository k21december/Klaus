"""Config accessors must not echo secret values."""

import json

import pytest

from klaus.core.config import config, require, runtime_info


def test_require_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KLAUS_TEST_MISSING_KEY", raising=False)
    with pytest.raises(RuntimeError, match="KLAUS_TEST_MISSING_KEY"):
        require("KLAUS_TEST_MISSING_KEY")


def test_runtime_info_hides_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value")
    monkeypatch.setenv("KLAUS_OWNER_PASSWORD", "super-secret-gate")
    monkeypatch.setenv("KLAUS_PLANNER", "demo")
    info = runtime_info()
    blob = json.dumps(info)
    assert "sk-test-secret-value" not in blob
    assert "super-secret-gate" not in blob
    assert info["openai_configured"] is True
    assert info["public_signups"] is False
    assert "secret" not in repr(config).lower()
