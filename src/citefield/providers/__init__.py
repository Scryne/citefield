"""Model providers behind one call: page images + a prompt in, text out, with usage recorded (K-Model, S3).

The provider is swappable on purpose. S3 measured a local vision model on par with Claude for values but weaker for
locations, and a text-only model collapsing on receipts, so the choice belongs to the user, not to the code.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from importlib import resources
from typing import Any, Protocol

KNOWN = ("anthropic", "openai", "ollama", "claude-code")


@dataclass(frozen=True)
class ReadResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # when the provider reports it
    seconds: float = 0.0


class CutShort(RuntimeError):
    """The answer stopped at the model's output limit: what is there may be missing values."""

    def __init__(self, limit: int | None = None) -> None:
        at = f" at {limit:,} output tokens" if limit else ""
        super().__init__(f"The model's answer was cut short{at}, so values may be missing. Split the document.")


class Provider(Protocol):
    name: str
    model: str

    def read(self, prompt: str, images: list[bytes], json_schema: dict[str, Any] | None = None) -> ReadResult: ...


def defaults() -> dict[str, dict[str, str]]:
    text = resources.files("citefield").joinpath("models.toml").read_text("utf-8")
    providers: dict[str, dict[str, str]] = tomllib.loads(text)["providers"]
    return providers


def get(name: str, model: str | None = None, **options: Any) -> Provider:
    if name not in KNOWN:
        raise ValueError(f"unknown provider {name!r}; known: {', '.join(KNOWN)}")
    conf = {**defaults().get(name, {}), **({"model": model} if model else {}), **options}
    if name == "openai" and not conf.get("model"):
        raise ValueError("the openai provider has no default model; set CITEFIELD_MODEL or --model")
    if name == "claude-code" and conf.pop("base_url", None):
        raise ValueError("the claude-code provider takes no base URL; unset CITEFIELD_BASE_URL")
    if name == "anthropic":
        from citefield.providers.anthropic import AnthropicProvider

        return AnthropicProvider(**conf)
    if name == "ollama":
        from citefield.providers.ollama import OllamaProvider

        return OllamaProvider(**conf)
    if name == "openai":
        from citefield.providers.openai_compat import OpenAICompatibleProvider

        return OpenAICompatibleProvider(name=name, **conf)
    from citefield.providers.claude_code import ClaudeCodeProvider

    return ClaudeCodeProvider(**conf)


def from_env(name: str | None = None, model: str | None = None) -> Provider:
    """The provider the command line or the environment asks for; an argument wins over its variable. One place for
    the CLI and the server, so private mode (Ollama) set in the environment holds for both."""
    env_name = os.environ.get("CITEFIELD_PROVIDER") or "anthropic"
    chosen = name or env_name
    options = {}
    if chosen == env_name:  # the variables describe the provider they were set with
        model = model or os.environ.get("CITEFIELD_MODEL") or None
        if base_url := os.environ.get("CITEFIELD_BASE_URL"):
            options["base_url"] = base_url
    return get(chosen, model, **options)
