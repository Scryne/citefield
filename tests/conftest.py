"""Tests never see the developer's settings, keys or data folder."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path_factory):
    for name in list(os.environ):
        if name.startswith(("CITEFIELD_", "ANTHROPIC_", "OPENAI_", "OLLAMA_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("CITEFIELD_DATA", str(tmp_path_factory.mktemp("citefield-data")))
