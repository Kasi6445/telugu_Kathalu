"""Spend guard: no paid AI call can happen unless AI_ENABLED=true, and each
run stops at AI_MAX_CALLS_PER_RUN / AI_MAX_USD_PER_RUN."""
import subprocess
import sys
from pathlib import Path

import pytest

import lib.config as config
import lib.cost_tracker as ct

ROOT = Path(__file__).resolve().parent.parent


class _FakeModels:
    def __init__(self):
        self.calls = 0

    def generate_content(self, model, contents, config=None, **kwargs):
        self.calls += 1

        class R:
            usage_metadata = None
            text = "{}"
        return R()

    def generate_images(self, *a, **k):
        self.calls += 1
        return object()


class _FakeClient:
    def __init__(self):
        self.models = _FakeModels()


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    ct.reset_run_budget()
    for key in ("AI_ENABLED", "AI_MAX_CALLS_PER_RUN", "AI_MAX_USD_PER_RUN"):
        monkeypatch.delenv(key, raising=False)
    yield
    ct.reset_run_budget()


def test_ai_is_off_by_default():
    assert config.ai_enabled() is False
    with pytest.raises(config.AIDisabledError):
        config.make_client()


def test_guard_errors_are_not_swallowed_by_except_exception():
    assert not issubclass(config.AIDisabledError, Exception)
    assert not issubclass(ct.BudgetExceededError, Exception)


def test_existing_client_stops_when_switch_turned_off(monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "true")
    client = ct.CostTrackedClient(_FakeClient())
    client.models.generate_content(model="gemini-2.5-flash", contents="hi")
    monkeypatch.setenv("AI_ENABLED", "false")
    with pytest.raises(config.AIDisabledError):
        client.models.generate_content(model="gemini-2.5-flash", contents="hi")
    assert client._real.models.calls == 1


def test_call_budget_stops_before_the_call(monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("AI_MAX_CALLS_PER_RUN", "3")
    client = ct.CostTrackedClient(_FakeClient())
    for _ in range(3):
        client.models.generate_content(model="gemini-2.5-flash", contents="x")
    with pytest.raises(ct.BudgetExceededError):
        client.models.generate_content(model="gemini-2.5-flash", contents="x")
    assert client._real.models.calls == 3


def test_usd_budget_counts_images(monkeypatch):
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("AI_MAX_USD_PER_RUN", "0.10")
    client = ct.CostTrackedClient(_FakeClient())
    client.models.generate_images(model="imagen-4.0-generate-001", prompt="a")
    client.models.generate_images(model="imagen-4.0-generate-001", prompt="b")
    with pytest.raises(ct.BudgetExceededError):
        client.models.generate_images(model="imagen-4.0-generate-001", prompt="c")
    assert client._real.models.calls == 2


def test_generate_py_spends_nothing_when_off():
    env = {"PATH": "/usr/bin:/bin", "AI_ENABLED": "false", "GCP_PROJECT_ID": "dummy"}
    r = subprocess.run([sys.executable, "generate.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "no money spent" in r.stdout
