"""Command line: extract one document, serve the API and review UI, or run an evaluation."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path

from citefield import __version__


def _data_dir(arg: str | None) -> Path:
    return Path(arg or os.environ.get("CITEFIELD_DATA") or Path.home() / ".citefield")


def cmd_extract(a: argparse.Namespace) -> int:
    from citefield import providers
    from citefield.extract import extract
    from citefield.ingest.cache import read_cached
    from citefield.schema import load
    from citefield.service import results
    from citefield.verify import verify

    data_dir = _data_dir(a.data)
    own = data_dir / "schemas" / f"{a.schema}.json"  # a schema saved in the UI works here by the same name
    schema = load(str(own) if Path(a.schema).name == a.schema and own.is_file() else a.schema)
    provider = providers.from_env(a.provider, a.model)
    doc = read_cached(Path(a.file).read_bytes(), data_dir / "ingest")
    ex = extract(doc, schema, provider)
    verdict = verify(ex, schema)
    out = [
        {
            "field": f.field,
            "value": f.value,
            "item": f.item,
            "status": d.status,
            "reasons": d.reasons,
            "page": None if f.page is None else f.page + 1,
            "box": f.box,
        }
        for f, d in results(ex, verdict)
    ]
    json.dump({"fields": out, "rules": [r.__dict__ for r in verdict.rules]}, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


def cmd_serve(a: argparse.Namespace) -> int:
    import uvicorn

    from citefield import providers
    from citefield.api import create_app

    # the settings screen and the worker read the environment; an argument given here wins over it
    if a.provider and a.provider != (os.environ.get("CITEFIELD_PROVIDER") or "anthropic"):
        os.environ["CITEFIELD_PROVIDER"] = a.provider
        for other in ("CITEFIELD_MODEL", "CITEFIELD_BASE_URL"):  # they describe the provider they were set with
            os.environ.pop(other, None)
    if a.model:
        os.environ["CITEFIELD_MODEL"] = a.model
    if (name := os.environ.get("CITEFIELD_PROVIDER") or "anthropic") not in providers.KNOWN:
        raise ValueError(f"unknown provider {name!r}; known: {', '.join(providers.KNOWN)}")
    uvicorn.run(create_app(_data_dir(a.data), host=a.host), host=a.host, port=a.port)
    return 0


def cmd_eval(a: argparse.Namespace) -> int:
    from citefield.eval.run import main as run

    run(a.rest)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="citefield", description="Document field extraction with cited sources.")
    p.add_argument("--version", action="version", version=f"citefield {__version__}")
    p.add_argument("--debug", action="store_true", help="show the full traceback of an error")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("extract", help="extract fields from one document and print JSON")
    e.add_argument("file")
    e.add_argument(
        "--schema",
        default="invoice",
        help="bundled template (invoice, receipt), a schema saved in the UI, or a JSON schema file",
    )
    e.add_argument(
        "--provider", help="anthropic, openai, ollama or claude-code (default $CITEFIELD_PROVIDER, then anthropic)"
    )
    e.add_argument("--model")
    e.add_argument("--data", help="data directory (default ~/.citefield)")
    e.set_defaults(fn=cmd_extract)

    s = sub.add_parser("serve", help="run the API and the review UI")
    s.add_argument("--host", default="127.0.0.1", help="v1 has no login: keep it on localhost unless you add one")
    s.add_argument("--port", type=int, default=8484)
    s.add_argument("--provider", help="default $CITEFIELD_PROVIDER, then anthropic")
    s.add_argument("--model")
    s.add_argument("--data")
    s.set_defaults(fn=cmd_serve)

    v = sub.add_parser("eval", help="evaluate on a labelled dataset (see citefield.eval.run)")
    v.add_argument("rest", nargs=argparse.REMAINDER)
    v.set_defaults(fn=cmd_eval)

    a = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a redirected stream is cp1252 or cp1254 on Windows and cannot hold "₺"
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    try:
        return int(a.fn(a))
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # one line for a person; --debug for the traceback
        if a.debug:
            raise
        print(f"citefield: {e or type(e).__name__}", file=sys.stderr)
        return 1
