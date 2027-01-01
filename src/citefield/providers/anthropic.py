"""Claude through the Anthropic API. The key comes from ANTHROPIC_API_KEY and stays on the server."""

from __future__ import annotations

import base64
import io
import time
from typing import Any

from PIL import Image, UnidentifiedImageError

from citefield.providers import CutShort, ReadResult

# $ per million tokens (input, output), platform.claude.com pricing page, 2027-01-01. Unknown models report no cost.
PRICES = {"claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}
LONG_PROMPT = 100_000  # input tokens; above it some models cost more
LONG_PRICES = {"claude-haiku-5-5": (0.50, 2.50)}


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float | None:
    price = LONG_PRICES.get(model) if tokens_in > LONG_PROMPT else None
    price = price or PRICES.get(model)
    return (tokens_in * price[0] + tokens_out * price[1]) / 1e6 if price else None


# platform.claude.com vision page, 2027-01-01: at most 8000 px per side; the API scales anything above 2576 px down
# itself, so a smaller copy loses nothing. Boxes come from word ids, never from the image the model saw.
MAX_SIDE = 2576
MAX_BYTES = 5 * 1024 * 1024 * 3 // 4  # 5 MB after base64, the limit of the strictest platform


def _fit(png: bytes) -> tuple[str, bytes]:
    """The page as the API takes it: a phone photo as PNG is easily 20 MB."""
    try:
        with Image.open(io.BytesIO(png)) as im:
            if max(im.size) <= MAX_SIDE and len(png) <= MAX_BYTES:
                return "image/png", png
            small = im.convert("RGB")
    except UnidentifiedImageError:  # not ours to judge: the API names what it does not accept
        return "image/png", png
    small.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "PNG")
    if buf.tell() <= MAX_BYTES:
        return "image/png", buf.getvalue()
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=92)
    return "image/jpeg", buf.getvalue()


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, max_tokens: int = 8192, base_url: str | None = None, client: Any = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic(base_url=base_url)
        self.client, self.model, self.max_tokens = client, model, max_tokens

    def read(self, prompt: str, images: list[bytes], json_schema: dict[str, Any] | None = None) -> ReadResult:
        content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": media, "data": base64.b64encode(data).decode()},
            }
            for media, data in map(_fit, images)
        ]
        content.append({"type": "text", "text": prompt})
        extra = {"output_config": {"format": {"type": "json_schema", "schema": json_schema}}} if json_schema else None
        t0 = time.perf_counter()
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            messages=[{"role": "user", "content": content}],
            extra_body=extra,
        )
        seconds = time.perf_counter() - t0
        if getattr(msg, "stop_reason", None) == "max_tokens":
            raise CutShort(self.max_tokens)
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        tin, tout = int(msg.usage.input_tokens), int(msg.usage.output_tokens)
        return ReadResult(text, self.model, tin, tout, cost_usd(self.model, tin, tout), seconds)
