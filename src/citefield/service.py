"""Processing documents and applying review decisions, shared by the API, the worker and the CLI."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from citefield.extract import Extracted, Extraction, cite_check, extract, place
from citefield.ingest import Document, Word
from citefield.ingest.cache import cached_page, forget, read_cached
from citefield.providers import Provider
from citefield.schema import Schema, load
from citefield.store import Store
from citefield.store.models import DocumentRow, FieldRow
from citefield.verify import Decision, Verdict, check_rules, omitted, verify

log = logging.getLogger("citefield")

MAX_UPLOAD = 25 * 1024 * 1024
ACCEPTED = (b"%PDF-", b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"RIFF")  # PDF, PNG, JPEG, TIFF, WebP
ACCEPTED_TYPES = ("PDF", "PNG", "JPEG", "TIFF", "WebP")


def accepted(data: bytes) -> bool:
    return data.startswith(ACCEPTED) and (not data.startswith(b"RIFF") or data[8:12] == b"WEBP")


MAX_ATTEMPTS = 3  # a document that takes the program down with it is not tried forever
MAX_VALUE = 10_000


class Conflict(Exception):
    """Someone else decided on this field since the reviewer loaded it."""


class NothingFound(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "Neither read found any of the schema's fields. Check that the schema fits this document, then retry."
        )


def results(ex: Extraction, verdict: Verdict) -> list[tuple[Extracted, Decision]]:
    """What a person gets to see: read 1's values and, for review, those only the second read found."""
    rows = list(zip(ex.fields, verdict.decisions, strict=True)) + omitted(verdict, ex.fields)
    if not rows:
        raise NothingFound  # never "checked" with nothing in it
    return rows


class Service:
    def __init__(self, data_dir: Path, provider: Callable[[], Provider]) -> None:
        self.dir = data_dir
        self.store = Store(data_dir)
        self.provider = provider
        (data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        self._review = threading.Lock()  # read, compare and write of one decision belong together

    @staticmethod
    def schema_name_ok(name: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ValueError("schema names are letters, digits, _ and -")

    def schema(self, name: str) -> Schema:
        self.schema_name_ok(name)
        custom = self.dir / "schemas" / f"{name}.json"
        return load(str(custom) if custom.exists() else name)

    def submit(self, filename: str, data: bytes, schema_name: str) -> str:
        if len(data) > MAX_UPLOAD:
            raise ValueError(f"file is larger than {MAX_UPLOAD // (1024 * 1024)} MB")
        if not accepted(data):
            raise ValueError("unsupported file type; send a PDF, PNG, JPEG, TIFF or WebP")
        self.schema(schema_name)  # fail now, not in the worker
        with self.store.session() as s:
            row = DocumentRow(
                filename=clean_name(filename), sha256=hashlib.sha256(data).hexdigest(), schema_name=schema_name
            )
            s.add(row)
            s.flush()
            (self.dir / "uploads" / row.id).write_bytes(data)
            return row.id

    def duplicate_of(self, doc_id: str) -> str | None:
        """An earlier document made from the same file, so a double upload can be pointed out."""
        with self.store.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None:
                return None
            return s.scalar(
                select(DocumentRow.id)
                .where(DocumentRow.sha256 == row.sha256, DocumentRow.id != doc_id)
                .order_by(DocumentRow.created_at)
                .limit(1)
            )

    def document(self, data: bytes) -> Document:
        return read_cached(data, self.dir / "ingest")

    def page_image(self, doc_id: str, sha: str, index: int) -> bytes | None:
        """A page's image; read from the cache without loading the document when it is there."""
        if (png := cached_page(sha, self.dir / "ingest", index)) is not None:
            return png
        pages = self.document((self.dir / "uploads" / doc_id).read_bytes()).pages
        return pages[index].image if 0 <= index < len(pages) else None

    def delete(self, doc_id: str) -> bool:
        with self.store.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None:
                return False
            sha = row.sha256
            s.delete(row)
        (self.dir / "uploads" / doc_id).unlink(missing_ok=True)
        self._forget_pages(sha)
        return True

    def _forget_pages(self, sha: str) -> None:
        """Page images and words are document content: they go when the last document with this file goes."""
        with self.store.session() as s:
            if s.scalar(select(DocumentRow.id).where(DocumentRow.sha256 == sha).limit(1)) is None:
                forget(sha, self.dir / "ingest")

    def process(self, doc_id: str) -> None:
        with self.store.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None:
                return
            schema_name, sha = row.schema_name, row.sha256
        try:
            self._process(doc_id, schema_name)
        except Exception as e:  # recorded on the document; the worker keeps going
            log.exception("processing %s failed", doc_id)
            self._fail(doc_id, str(e) or type(e).__name__)
        self._forget_pages(sha)  # deleted while it was being read

    def _fail(self, doc_id: str, error: str) -> None:
        error = error.encode("utf-8", "replace").decode("utf-8")[:2000]
        with self.store.session() as s:
            s.execute(
                update(DocumentRow)
                .where(DocumentRow.id == doc_id, DocumentRow.status != "ready")
                .values(status="failed", error=error)
            )

    def _process(self, doc_id: str, schema_name: str) -> None:
        try:
            schema = self.schema(schema_name)
        except FileNotFoundError:
            raise RuntimeError(f"The schema {schema_name!r} no longer exists. Add it again, then retry.") from None
        doc = self.document((self.dir / "uploads" / doc_id).read_bytes())
        provider = self.provider()
        ex = extract(doc, schema, provider)
        verdict = verify(ex, schema)
        rows = results(ex, verdict)
        with self.store.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None or row.status == "ready":  # a second server on this folder was faster; keep its reviews
                return
            # the model that answered, not the alias it was asked by
            row.provider, row.model = provider.name, ex.reads[0].model if ex.reads else provider.model
            row.pages = [
                {"index": p.index, "width": p.width, "height": p.height, "source": p.source} for p in doc.pages
            ]
            row.words = [
                {"id": w.id, "text": w.text, "box": list(w.box), "page": w.page, "line": w.line} for w in doc.words
            ]
            row.rules = [asdict(r) for r in verdict.rules]
            row.possibly_missed = [
                {"field": m.field, "value": m.value, "item": m.item} for m in verdict.possibly_missed
            ]
            row.usage = {"reads": [asdict(r) | {"text": None} for r in ex.reads], "dropped_by_type_gate": ex.dropped}
            row.fields = [
                FieldRow(
                    position=i,
                    name=f.field,
                    value=f.value,
                    extracted_value=f.value,
                    item=f.item,
                    confidence=f.confidence,
                    evidence=list(f.evidence),
                    citation=f.citation,
                    box=list(f.box) if f.box else None,
                    page=f.page,
                    status=d.status,
                    reasons=d.reasons,
                )
                for i, (f, d) in enumerate(rows)
            ]
            row.status, row.error = "ready", None

    def claim_next(self) -> str | None:
        with self.store.session() as s:
            doc_id = s.scalar(
                select(DocumentRow.id).where(DocumentRow.status == "queued").order_by(DocumentRow.created_at).limit(1)
            )
            if doc_id is None:
                return None
            claimed = s.execute(
                update(DocumentRow)
                .where(DocumentRow.id == doc_id, DocumentRow.status == "queued")
                .values(status="processing", attempts=DocumentRow.attempts + 1)
            )
            return doc_id if getattr(claimed, "rowcount", 0) else None  # 0 when another worker won the race

    def retry(self, doc_id: str) -> None:
        with self.store.session() as s:
            s.execute(
                update(DocumentRow)
                .where(DocumentRow.id == doc_id, DocumentRow.status == "failed")
                .values(status="queued", error=None, attempts=0)
            )

    def recover(self) -> None:
        """Documents left in processing by a crash or a stop go back to the queue, unless it was them that caused it."""
        stuck = DocumentRow.status == "processing"
        gave_up = f"Reading this document was interrupted {MAX_ATTEMPTS} times, so it was set aside."
        with self.store.session() as s:
            s.execute(
                update(DocumentRow)
                .where(stuck, DocumentRow.attempts >= MAX_ATTEMPTS)
                .values(status="failed", error=gave_up)
            )
            s.execute(update(DocumentRow).where(stuck).values(status="queued"))

    def review(
        self,
        doc_id: str,
        field_id: int,
        *,
        value: str | None,
        word_ids: list[int] | None,
        approve: bool,
        version: int | None = None,
    ) -> FieldRow:
        """One decision of a reviewer. With `version`, it is refused when the field changed since they loaded it: an
        approval must never confirm a value the reviewer did not see."""
        if value is not None:
            value = value.encode("utf-8", "replace").decode("utf-8").strip()
            if len(value) > MAX_VALUE:
                raise ValueError(f"values have at most {MAX_VALUE} characters")
        with self._review, self.store.session() as s:
            f = s.get(FieldRow, field_id)
            if f is None or f.document_id != doc_id:
                raise KeyError(field_id)
            if version is not None and version != f.version:
                raise Conflict
            if value is None and word_ids is None and not approve:
                return f
            new = f.value if value is None else value
            changed = new != f.value
            if word_ids is not None or changed:
                schema = self._schema_or_none(f.document.schema_name)
                kind = schema.kind_of(f.name) if schema else "text"
                words = {w["id"]: _word(w) for w in f.document.words}
                if any(i not in words for i in word_ids or ()):
                    raise ValueError("unknown word id")
                if word_ids is not None:
                    ids, f.citation = cite_check(new, word_ids, words, kind)
                    box, f.page = place(ids, words)
                    f.evidence, f.box = ids, list(box) if box else None
                else:  # the box stays where the reviewer saw it; only what it says about the value is judged again
                    f.citation = cite_check(new, [i for i in f.evidence if i in words], words, kind)[1]
            f.value = new
            f.status = "approved" if new == f.extracted_value else "corrected"
            f.reviewed_at = datetime.now(UTC)
            f.version += 1
            if changed:
                self._recheck(f.document)
            return f

    def _schema_or_none(self, name: str) -> Schema | None:
        try:
            return self.schema(name)
        except (OSError, ValueError, KeyError, TypeError):
            return None  # deleted or edited by hand since; the stored results stay as they are

    def _recheck(self, d: DocumentRow) -> None:
        """The arithmetic again on the corrected values, so the checks never describe a value that is gone."""
        if schema := self._schema_or_none(d.schema_name):
            fields = [Extracted(f.name, f.value, f.item) for f in d.fields]
            d.rules = [asdict(r) for r in check_rules(fields, schema)]


def clean_name(filename: str) -> str:
    """The name for display and for exports: no folders, no control or direction-changing characters. The file itself
    is stored under the document's id, never under this name."""
    name = filename.encode("utf-8", "replace").decode("utf-8").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp")).strip()
    return name[:255] or "document"


def _word(w: dict[str, Any]) -> Word:
    x0, y0, x1, y1 = w["box"]
    return Word(w["id"], w["text"], (x0, y0, x1, y1), w["page"], w["line"], "ocr")


class Worker(threading.Thread):
    def __init__(self, service: Service, idle: float = 0.5) -> None:
        super().__init__(daemon=True, name="citefield-worker")
        self.service, self.idle, self.stopped = service, idle, threading.Event()

    def run(self) -> None:
        recovered = False
        while not self.stopped.is_set():
            try:
                if not recovered:
                    self.service.recover()
                    recovered = True
                doc_id = self.service.claim_next()
                if doc_id is not None:
                    self.service.process(doc_id)
                    continue
            except Exception:  # a locked or full disk passes; a dead worker would leave every upload waiting
                log.exception("the worker hit an error and goes on")
                recovered = False  # puts a document it was holding back in the queue
            self.stopped.wait(self.idle)

    def stop(self) -> None:
        self.stopped.set()
