import io
import json
import sys

import pytest
from test_api import FakeProvider, receipt_pdf

from citefield import cli, providers


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "r.pdf"
    path.write_bytes(receipt_pdf())
    return str(path)


def test_private_mode_in_the_environment_holds_for_extract(monkeypatch, pdf, tmp_path, capsys):
    """With CITEFIELD_PROVIDER=ollama set, `citefield extract` used to send the document to the default cloud API."""
    asked = []
    monkeypatch.setenv("CITEFIELD_PROVIDER", "ollama")
    monkeypatch.setenv("CITEFIELD_MODEL", "my-model")
    monkeypatch.setenv("CITEFIELD_BASE_URL", "http://gpu-box:11434")
    monkeypatch.setattr(providers, "get", lambda *a, **k: asked.append((a, k)) or FakeProvider())
    assert cli.main(["extract", pdf, "--schema", "receipt", "--data", str(tmp_path / "d")]) == 0
    assert asked == [(("ollama", "my-model"), {"base_url": "http://gpu-box:11434"})]
    out = json.loads(capsys.readouterr().out)
    assert {f["status"] for f in out["fields"]} == {"auto"}


def test_an_argument_wins_and_does_not_inherit_the_other_providers_settings(monkeypatch):
    asked = []
    monkeypatch.setenv("CITEFIELD_PROVIDER", "ollama")
    monkeypatch.setenv("CITEFIELD_MODEL", "qwen")
    monkeypatch.setenv("CITEFIELD_BASE_URL", "http://gpu-box:11434")
    monkeypatch.setattr(providers, "get", lambda *a, **k: asked.append((a, k)))
    providers.from_env("anthropic")
    providers.from_env(None, "llama")
    assert asked == [(("anthropic", None), {}), (("ollama", "llama"), {"base_url": "http://gpu-box:11434"})]


def test_serve_argument_wins_over_the_environment(monkeypatch, tmp_path):
    import os

    import uvicorn

    ran = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: ran.append((os.environ["CITEFIELD_PROVIDER"], k)))
    monkeypatch.setenv("CITEFIELD_PROVIDER", "anthropic")
    assert cli.main(["serve", "--provider", "ollama", "--data", str(tmp_path)]) == 0
    assert ran == [("ollama", {"host": "127.0.0.1", "port": 8484})]
    assert cli.main(["serve", "--provider", "nope", "--data", str(tmp_path)]) == 1 and len(ran) == 1


def test_a_schema_saved_in_the_ui_works_by_name(monkeypatch, pdf, tmp_path, capsys):
    (tmp_path / "d" / "schemas").mkdir(parents=True)
    (tmp_path / "d" / "schemas" / "mine.json").write_text('{"fields": [{"name": "total", "kind": "amount"}]}', "utf-8")
    monkeypatch.setattr(providers, "get", lambda *a, **k: FakeProvider())
    assert cli.main(["extract", pdf, "--schema", "mine", "--data", str(tmp_path / "d")]) == 0
    assert [f["field"] for f in json.loads(capsys.readouterr().out)["fields"]] == ["total"]


@pytest.mark.parametrize(
    "args,message",
    [
        (["extract", "missing.pdf", "--provider", "ollama"], "missing.pdf"),
        (["extract", "missing.pdf", "--schema", "nope"], "unknown schema 'nope'"),
        (["extract", "missing.pdf", "--provider", "nope"], "unknown provider"),
        (["extract", "missing.pdf", "--provider", "openai"], "no default model"),
    ],
)
def test_errors_are_one_line(args, message, capsys):
    assert cli.main(args) == 1
    err = capsys.readouterr().err
    assert message in err and err.count("\n") == 1 and "Traceback" not in err


def test_output_is_utf8_whatever_the_console_uses(monkeypatch, pdf, tmp_path):
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(
        providers, "get", lambda *a, **k: type("P", (FakeProvider,), {"read": lambda *a, **k: _answer("₺7,50 şube")})()
    )
    assert cli.main(["extract", pdf, "--schema", "receipt", "--data", str(tmp_path / "d")]) == 0
    out.flush()
    assert "₺7,50 şube" in out.buffer.getvalue().decode("utf-8")


def _answer(value):
    return providers.ReadResult(json.dumps({"fields": [{"field": "merchant", "value": value}]}), "fake")
