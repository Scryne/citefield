"""REST API and the bundled review UI. v1 is single-user and binds to localhost by default: there is no login."""

from __future__ import annotations

import ipaddress
import json
import os
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import defer, selectinload

from citefield import __version__, providers
from citefield.export import FORMATS, MANY_FORMATS
from citefield.providers import Provider
from citefield.schema import CHECKS, KINDS, Schema, parse
from citefield.service import ACCEPTED_TYPES, MAX_UPLOAD, Conflict, Service, Worker
from citefield.store.models import DocumentRow, FieldRow
from citefield.verify import trigger

BUNDLED_SCHEMAS = ("invoice", "receipt")
# "new" is the address of the schema editor; the rest are devices on Windows, whatever their extension
RESERVED_SCHEMAS = {"new", "con", "prn", "aux", "nul", *(f"{d}{i}" for d in ("com", "lpt") for i in range(10))}


class FieldOut(BaseModel):
    id: int
    name: str
    value: str
    extracted_value: str
    item: int | None
    confidence: float | None
    citation: str
    evidence: list[int]
    box: list[float] | None
    page: int | None
    status: str
    reasons: list[str]
    triggers: list[str]  # the checks behind the reasons: citation, confidence, second_read, rule, collision, line_item
    version: int  # send it back with a decision, so it is refused when the field changed in the meantime


class DocumentSummary(BaseModel):
    id: str
    filename: str
    schema_name: str
    status: str
    error: str | None
    to_review: int
    fields: int
    counts: dict[str, int]  # fields by status: auto, review, approved, corrected
    page_count: int
    model: str | None
    created_at: str
    updated_at: str


class DocumentOut(DocumentSummary):
    pages: list[dict[str, Any]]
    rules: list[dict[str, Any]]
    possibly_missed: list[dict[str, Any]]
    field_list: list[FieldOut]


class FieldPatch(BaseModel):
    value: str | None = None
    word_ids: list[int] | None = None
    approve: bool = False
    version: int | None = None


def _field(f: FieldRow) -> FieldOut:
    return FieldOut(
        id=f.id,
        name=f.name,
        value=f.value,
        extracted_value=f.extracted_value,
        item=f.item,
        confidence=f.confidence,
        citation=f.citation,
        evidence=f.evidence,
        box=f.box,
        page=f.page,
        status=f.status,
        reasons=f.reasons,
        triggers=list(dict.fromkeys(trigger(r) for r in f.reasons)),
        version=f.version,
    )


def _utc(t: datetime) -> datetime:
    # SQLite hands datetimes back without their zone; they are stored in UTC
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _summary(d: DocumentRow) -> dict[str, Any]:
    counts = Counter(f.status for f in d.fields)
    return {
        "id": d.id,
        "filename": d.filename,
        "schema_name": d.schema_name,
        "status": d.status,
        "error": d.error,
        "to_review": counts["review"],
        "fields": len(d.fields),
        "counts": {k: counts[k] for k in ("auto", "review", "approved", "corrected")},
        "page_count": len(d.pages),
        "model": d.model,
        "created_at": _utc(d.created_at).isoformat(),
        "updated_at": _utc(d.updated_at).isoformat(),
    }


def _schema(name: str, sc: Schema, bundled: bool) -> dict[str, Any]:
    """A schema as JSON, leaving out unset options, so what the API returns is what a user would write."""
    return {
        "name": name,
        "description": sc.description,
        "bundled": bundled,
        "fields": [
            {k: v for k, v in vars(f).items() if k in ("name", "kind") or v not in (None, "", False)} for f in sc.fields
        ],
        "rules": [
            {k: list(v) if isinstance(v, tuple) else v for k, v in vars(r).items() if v not in (None, ())}
            for r in sc.rules
        ],
    }


def default_provider() -> Callable[[], Provider]:
    return providers.from_env


def _host_allowed(host: str, extra: frozenset[str]) -> bool:
    """There is no login, so a web page must not reach this server through a name its owner points at 127.0.0.1 (DNS
    rebinding). Such a name has a dot; addresses, localhost and names on the local network do not need listing."""
    name = host if host.endswith("]") else host.rsplit(":", 1)[0]
    name = name.strip("[]").rstrip(".").lower()
    if "*" in extra or name in extra or name.endswith(".localhost") or "." not in name:
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def _cross_site(request: Request) -> bool:
    """A write sent by a page of another origin. Programs send neither header and are not affected."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return False
    if site := request.headers.get("sec-fetch-site"):
        return site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    return bool(origin) and urlsplit(origin or "").netloc != request.headers.get("host")


def _attachment(name: str) -> dict[str, str]:
    """RFC 6266: the real name in UTF-8, and an ASCII one for old clients."""
    plain = "".join(ch if ch.isascii() and ch.isprintable() and ch not in '"\\%;' else "_" for ch in name)
    return {"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"}


def _public_url(url: str | None) -> str | None:
    """The address without what may be secret in it: user, password and query."""
    if not url:
        return None
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc.rsplit('@', 1)[-1]}{u.path}"


def create_app(
    data_dir: Path, provider: Callable[[], Provider] | None = None, *, worker: bool = True, host: str | None = None
) -> FastAPI:
    service = Service(data_dir, provider or default_provider())
    background = Worker(service) if worker else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if background:
            background.start()
        yield
        if background:
            background.stop()

    app = FastAPI(title="Citefield", version=__version__, lifespan=lifespan)
    app.state.service = service
    names = [host or "", *os.environ.get("CITEFIELD_ALLOWED_HOSTS", "").split(",")]
    allowed_hosts = frozenset(n.strip().lower() for n in names if n.strip())

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Any]) -> Any:
        if not _host_allowed(request.headers.get("host", ""), allowed_hosts):
            return JSONResponse(
                {"detail": "unknown host name; add it to CITEFIELD_ALLOWED_HOSTS if this server is meant to answer it"},
                status_code=421,
            )
        if _cross_site(request):
            return JSONResponse({"detail": "requests from another site are refused"}, status_code=403)
        # the multipart body is parsed (and spooled to disk) before the endpoint runs: refuse a too large one up front
        if request.method == "POST" and request.url.path == "/api/documents":
            size = request.headers.get("content-length", "")
            if not size.isdecimal():
                return JSONResponse({"detail": "send the upload with a Content-Length"}, status_code=411)
            if int(size) > MAX_UPLOAD + 1024 * 1024:  # 1 MB of room for the multipart framing
                return JSONResponse(
                    {"detail": f"file is larger than {MAX_UPLOAD // (1024 * 1024)} MB"}, status_code=413
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        return response

    def get_doc(s: Any, doc_id: str) -> DocumentRow:
        d = s.get(DocumentRow, doc_id)
        if d is None:
            raise HTTPException(404, "document not found")
        return d  # type: ignore[no-any-return]

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        with service.store.session() as s:
            queued = s.scalar(select(func.count()).where(DocumentRow.status.in_(("queued", "processing"))))
        return {"status": "ok", "version": __version__, "queued": queued}

    @app.get("/api/settings")
    def settings() -> dict[str, Any]:
        """What this instance runs with, for the settings screen. Never a key: only whether one is set."""
        name = os.environ.get("CITEFIELD_PROVIDER", "anthropic")
        try:
            p = service.provider()
            model: str | None = p.model
            name = p.name
            problem = None
        except Exception as e:  # a missing key or package must not take the settings screen down with it
            problem = str(e)
            model = os.environ.get("CITEFIELD_MODEL") or None
        key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(name)
        return {
            "version": __version__,
            "provider": name,
            "model": model,
            "base_url": _public_url(os.environ.get("CITEFIELD_BASE_URL")),
            "provider_error": problem,
            "api_key_env": key,
            "api_key_set": bool(key and os.environ.get(key)),
            "data_dir": str(data_dir),
            "schemas_dir": str(data_dir / "schemas"),
            "max_upload_mb": MAX_UPLOAD // (1024 * 1024),
            "accepted_types": list(ACCEPTED_TYPES),
            "worker": bool(background and background.is_alive()),
            "kinds": list(KINDS),
            "checks": list(CHECKS),
        }

    @app.get("/api/stats")
    def stats(
        days: Annotated[int, Query(ge=1, le=90)] = 14,
        utc_offset: Annotated[int, Query(ge=-840, le=840, description="minutes east of UTC; where days begin")] = 0,
    ) -> dict[str, Any]:
        """Totals for the overview: documents and fields by status, why fields went to review, documents per day."""
        zone = timezone(timedelta(minutes=utc_offset))
        today = datetime.now(zone).date()
        start = today - timedelta(days=days - 1)
        with service.store.session() as s:
            # counted in the database, reading only the columns the totals need (no per-document field queries)
            by_status = Counter(
                dict(s.execute(select(DocumentRow.status, func.count()).group_by(DocumentRow.status)).all())
            )
            fields = Counter(dict(s.execute(select(FieldRow.status, func.count()).group_by(FieldRow.status)).all()))
            # once per check that sent a field to review, also after a person cleared it: the reasons stay
            triggers = Counter(
                t for reasons in s.scalars(select(FieldRow.reasons)) for t in {trigger(r) for r in reasons or []}
            )
            per_day = Counter(_utc(t).astimezone(zone).date() for t in s.scalars(select(DocumentRow.created_at)))
            seconds = [
                max((r.get("seconds", 0) for r in (u or {}).get("reads", [])), default=0)  # the reads run side by side
                for u in s.scalars(select(DocumentRow.usage).where(DocumentRow.status == "ready"))
            ]
            schemas = Counter(
                dict(s.execute(select(DocumentRow.schema_name, func.count()).group_by(DocumentRow.schema_name)).all())
            )
        checked = sum(fields.values())
        return {
            "documents": {k: by_status[k] for k in ("queued", "processing", "ready", "failed")},
            "fields": {k: fields[k] for k in ("auto", "review", "approved", "corrected")},
            "auto_share": fields["auto"] / checked if checked else None,
            "triggers": dict(triggers.most_common()),
            "per_day": [
                {"date": (start + timedelta(days=i)).isoformat(), "documents": per_day[start + timedelta(days=i)]}
                for i in range(days)
            ],
            "seconds_per_document": sum(seconds) / len(seconds) if seconds else None,
            "schemas": dict(schemas.most_common()),
        }

    def custom_schema(name: str) -> Path:
        try:
            service.schema_name_ok(name)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if name.lower() in RESERVED_SCHEMAS:
            raise HTTPException(422, f"{name!r} is a reserved name; choose another")
        if name.lower() in BUNDLED_SCHEMAS:  # also "Invoice": file names ignore case on Windows and macOS
            raise HTTPException(409, f"{name!r} is a bundled schema; save yours under another name")
        return data_dir / "schemas" / f"{name}.json"

    @app.get("/api/schemas")
    def schemas() -> list[dict[str, Any]]:
        own = sorted({p.stem for p in (data_dir / "schemas").glob("*.json")} - set(BUNDLED_SCHEMAS))
        out = []
        for n in (*BUNDLED_SCHEMAS, *own):
            try:
                out.append(_schema(n, service.schema(n), n in BUNDLED_SCHEMAS))
            except (OSError, ValueError, TypeError, AttributeError) as e:  # one broken file must not hide the others
                broken = Schema(n, "", ())
                out.append(_schema(n, broken, n in BUNDLED_SCHEMAS) | {"error": f"this schema file is broken: {e}"})
        return out

    @app.get("/api/schemas/{name}")
    def schema(name: str) -> dict[str, Any]:
        try:
            return _schema(name, service.schema(name), name in BUNDLED_SCHEMAS)
        except FileNotFoundError:
            raise HTTPException(404, "schema not found") from None
        except (OSError, ValueError, TypeError, AttributeError) as e:
            raise HTTPException(422, f"this schema cannot be used: {e}") from None

    @app.put("/api/schemas/{name}")
    def save_schema(
        name: str,
        body: Annotated[dict[str, Any], Body()],
        create: Annotated[bool, Query(description="refuse to overwrite an existing schema")] = False,
    ) -> dict[str, Any]:
        path = custom_schema(name)
        if create and path.exists():
            raise HTTPException(409, f"there is already a schema named {name!r}")
        try:
            sc = parse(body | {"name": name})
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise HTTPException(422, f"invalid schema: {e}") from None
        out = _schema(name, sc, False)
        path.parent.mkdir(parents=True, exist_ok=True)
        saved = {k: v for k, v in out.items() if k != "bundled"}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", "utf-8")
        tmp.replace(path)
        return out

    @app.delete("/api/schemas/{name}", status_code=204)
    def delete_schema(name: str) -> None:
        path = custom_schema(name)
        if not path.exists():
            raise HTTPException(404, "schema not found")
        path.unlink()

    @app.post("/api/documents", status_code=202)
    def upload(
        file: Annotated[UploadFile, File()], schema_name: Annotated[str, Form(alias="schema")] = "invoice"
    ) -> dict[str, str | None]:
        data = file.file.read(MAX_UPLOAD + 1)  # bounded: one byte past the limit is enough to refuse it
        try:
            doc_id = service.submit(file.filename or "document", data, schema_name)
        except FileNotFoundError:
            raise HTTPException(422, f"unknown schema {schema_name!r}") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return {"id": doc_id, "duplicate_of": service.duplicate_of(doc_id)}

    @app.get("/api/documents", response_model=list[DocumentSummary])
    def documents() -> list[dict[str, Any]]:
        with service.store.session() as s:
            rows = s.scalars(
                select(DocumentRow)
                .options(
                    selectinload(DocumentRow.fields),
                    *(defer(c) for c in (DocumentRow.words, DocumentRow.rules, DocumentRow.usage)),
                )
                .order_by(DocumentRow.created_at.desc())
            ).all()
            return [_summary(d) for d in rows]

    @app.get("/api/documents/{doc_id}", response_model=DocumentOut)
    def document(doc_id: str) -> dict[str, Any]:
        with service.store.session() as s:
            d = get_doc(s, doc_id)
            return _summary(d) | {
                "pages": d.pages,
                "rules": d.rules,
                "possibly_missed": d.possibly_missed,
                "field_list": [_field(f) for f in d.fields],
            }

    @app.post("/api/documents/{doc_id}/retry", status_code=202)
    def retry(doc_id: str) -> dict[str, str]:
        """A failed document goes back to the queue, for example after the provider settings were fixed."""
        with service.store.session() as s:
            d = get_doc(s, doc_id)
            if d.status != "failed":
                raise HTTPException(409, f"document is {d.status}")
        service.retry(doc_id)
        return {"id": doc_id}

    @app.get("/api/documents/{doc_id}/pages/{page}.png")
    def page_image(doc_id: str, page: int) -> Response:
        with service.store.session() as s:
            sha = get_doc(s, doc_id).sha256
        try:
            image = service.page_image(doc_id, sha, page - 1)
        except (OSError, ValueError) as e:  # the file could not be read, which is also why the document failed
            raise HTTPException(404, f"no page image: {e}") from None
        if image is None:
            raise HTTPException(404, "page not found")
        return Response(image, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/documents/{doc_id}/words")
    def words(doc_id: str, page: int | None = None) -> list[dict[str, Any]]:
        with service.store.session() as s:
            d = get_doc(s, doc_id)
            return [w for w in d.words if page is None or w["page"] == page - 1]

    @app.patch("/api/documents/{doc_id}/fields/{field_id}", response_model=FieldOut)
    def patch_field(doc_id: str, field_id: int, body: FieldPatch) -> FieldOut:
        try:
            f = service.review(
                doc_id,
                field_id,
                value=body.value,
                word_ids=body.word_ids,
                approve=body.approve,
                version=body.version,
            )
        except Conflict:
            raise HTTPException(409, "this value was changed by someone else; look at it again") from None
        except KeyError:
            raise HTTPException(404, "field not found") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return _field(f)

    @app.get("/api/documents/{doc_id}/export")
    def export(doc_id: str, format: Literal["json", "csv", "xlsx"] = "json") -> Response:
        fn, media = FORMATS[format]
        with service.store.session() as s:
            d = get_doc(s, doc_id)
            if d.status != "ready":
                raise HTTPException(409, f"document is {d.status}")
            body = fn(d)
            stem = Path(d.filename).stem or "document"
        return Response(body, media_type=media, headers=_attachment(f"{stem}.{format}"))

    @app.get("/api/export")
    def export_many(
        ids: Annotated[str, Query(description="comma-separated document ids")],
        format: Literal["json", "csv", "xlsx"] = "xlsx",
    ) -> Response:
        fn, media = MANY_FORMATS[format]
        wanted = list(dict.fromkeys(i for i in ids.split(",") if i))
        if not wanted:
            raise HTTPException(422, "no documents given")
        with service.store.session() as s:
            docs = [get_doc(s, i) for i in wanted]
            if not_ready := [d.filename for d in docs if d.status != "ready"]:
                raise HTTPException(409, f"not ready yet: {', '.join(not_ready)}")
            body = fn(docs)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
        name = f"citefield-{len(docs)}-documents-{stamp}.{format}"
        return Response(body, media_type=media, headers=_attachment(name))

    @app.delete("/api/documents/{doc_id}", status_code=204)
    def delete(doc_id: str) -> None:
        if not service.delete(doc_id):
            raise HTTPException(404, "document not found")

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def unknown(path: str) -> None:
        raise HTTPException(404, f"no such endpoint: /api/{path}")

    web = resources.files("citefield").joinpath("web")
    if web.is_dir() and web.joinpath("index.html").is_file():
        root = Path(str(web))
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

        public = {p.name for p in root.iterdir() if p.is_file() and p.name != "index.html"}  # favicon and such

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path in public:
                return FileResponse(root / path)
            # always asked for again, so a page from before an upgrade does not look for files that are gone
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
    else:

        @app.get("/", include_in_schema=False)
        def no_ui() -> PlainTextResponse:
            return PlainTextResponse(
                "The API is running, but this copy was installed without the review UI.\n"
                "Build it with `npm ci && npm run build` in ui/, then restart.\n",
                status_code=503,
            )

    return app
