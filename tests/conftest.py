"""Tests never call a paid model: model keys are removed from the environment for every test."""
import pytest


@pytest.fixture(autouse=True)
def no_model_keys(monkeypatch):
    for k in ("OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
