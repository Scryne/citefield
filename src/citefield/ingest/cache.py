"""Ingest results keyed by the document's SHA-256: OCR costs seconds per page, and the same file is often re-run."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Any

from citefield.ingest.models import Document, Page, Word
from citefield.ingest.reader import OcrEngine, read_document

log = logging.getLogger("citefield")

FORMAT = 2  # bump when ingest output changes, so stale entries are ignored (2: crop box, multi-page TIFF)


@cache
def _ocr_version() -> str:
    try:
        return metadata.version("rapidocr")
    except metadata.PackageNotFoundError:
        return ""


def _entry(cache_dir: Path, sha: str, force_ocr: bool = False) -> Path:
    return cache_dir / f"{sha}{'-ocr' if force_ocr else ''}"


def _saved(d: Path) -> dict[str, Any] | None:
    """What an entry holds, or None when it is absent, stale (other format, other OCR version) or damaged."""
    try:
        saved: dict[str, Any] = json.loads((d / "words.json").read_text("utf-8"))
        if saved["format"] != FORMAT:
            return None
        if saved["ocr"] != _ocr_version() and any(p["source"] == "ocr" for p in saved["pages"]):
            return None
        return saved
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("cache entry %s is damaged; reading the document again", d.name)
        return None


def read_cached(data: bytes, cache_dir: Path, *, ocr: OcrEngine | None = None, force_ocr: bool = False) -> Document:
    sha = hashlib.sha256(data).hexdigest()
    d = _entry(cache_dir, sha, force_ocr)
    if saved := _saved(d):
        try:
            pages = []
            for p in saved["pages"]:
                words = [Word(**{**w, "box": tuple(w["box"])}) for w in p.pop("words")]
                pages.append(Page(**p, image=(d / f"page-{p['index']}.png").read_bytes(), words=words))
            return Document(sha, pages)
        except (OSError, KeyError, TypeError):
            log.warning("cache entry %s is damaged; reading the document again", d.name)
    doc = read_document(data, ocr=ocr, force_ocr=force_ocr)
    _write(d, doc)
    return doc


def _write(d: Path, doc: Document) -> None:
    """Written beside the entry and moved into place, so a crash never leaves half an entry behind."""
    d.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".new-", dir=d.parent))
    try:
        for p in doc.pages:
            (tmp / f"page-{p.index}.png").write_bytes(p.image)
        pages = [
            {
                "index": p.index,
                "width": p.width,
                "height": p.height,
                "source": p.source,
                "words": [w.__dict__ for w in p.words],
            }
            for p in doc.pages
        ]
        meta = {"format": FORMAT, "ocr": _ocr_version(), "pages": pages}
        (tmp / "words.json").write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        tmp.rename(d)
    except OSError:  # another reader has the entry open or just wrote it: the document is read, only not cached
        log.warning("could not cache %s", d.name, exc_info=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cached_page(sha: str, cache_dir: Path, index: int) -> bytes | None:
    """One page image without loading the whole document; None when the entry does not hold it."""
    d = _entry(cache_dir, sha)
    if _saved(d) is None:
        return None
    try:
        return (d / f"page-{index}.png").read_bytes()
    except OSError:
        return None


def forget(sha: str, cache_dir: Path) -> None:
    """Remove a document's page images and words."""
    for force_ocr in (False, True):
        shutil.rmtree(_entry(cache_dir, sha, force_ocr), ignore_errors=True)
