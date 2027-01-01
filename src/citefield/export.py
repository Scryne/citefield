"""Approved data out: JSON, CSV and XLSX. Every row keeps its page and box, so a value stays traceable after export."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from citefield.store.models import DocumentRow

COLUMNS = ("field", "value", "item", "status", "page", "x0", "y0", "x1", "y1", "reasons")


def _rows(doc: DocumentRow) -> list[dict[str, Any]]:
    out = []
    for f in doc.fields:
        box: list[float | None] = list(f.box) if f.box else [None] * 4
        out.append(
            {
                "field": f.name,
                "value": f.value,
                "item": f.item,
                "status": f.status,
                "page": None if f.page is None else f.page + 1,
                "x0": box[0],
                "y0": box[1],
                "x1": box[2],
                "y1": box[3],
                "reasons": "; ".join(f.reasons),
            }
        )
    return out


def _json(doc: DocumentRow) -> dict[str, Any]:
    return {
        "id": doc.id,
        "filename": doc.filename,
        "schema": doc.schema_name,
        "status": doc.status,
        "model": doc.model,
        "fields": [
            {
                "field": f.name,
                "value": f.value,
                "extracted_value": f.extracted_value,
                "item": f.item,
                "status": f.status,
                "reasons": f.reasons,
                "page": None if f.page is None else f.page + 1,
                "box": f.box,  # page pixels, origin top-left, at the page image's size
            }
            for f in doc.fields
        ],
        "pages": doc.pages,
        "rules": doc.rules,
        "possibly_missed": doc.possibly_missed,
    }


def to_json(doc: DocumentRow) -> bytes:
    return json.dumps(_json(doc), ensure_ascii=False, indent=2).encode("utf-8")


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")
_SIGNED_NUMBER = re.compile(r"[+-]\s*[$€£¥₺₹₩₽₫]?\s*\d[\d.,' ]*\s*[%$€£¥₺₹₩₽₫]?")


def _safe(v: Any) -> Any:
    """Spreadsheet formula injection: a value read from a document must not start a formula when opened. Signed
    numbers ("-3.00", "-$3.00") are left alone; they are data, not formulas."""
    if not isinstance(v, str) or not v.startswith(_FORMULA_START) or _SIGNED_NUMBER.fullmatch(v):
        return v
    return "'" + v


def to_csv(doc: DocumentRow) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in _rows(doc):
        w.writerow({k: _safe(v) for k, v in r.items()})
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM: Excel opens UTF-8 correctly


def _write_row(sheet: Any, row: int, values: list[Any]) -> None:
    for col, v in enumerate(values):
        if isinstance(v, str):
            sheet.write_string(row, col, v)  # never parsed as a formula, a link or a number
        elif v is not None:
            sheet.write_number(row, col, v)


def _item_rows(doc: DocumentRow) -> list[tuple[int, dict[str, str]]]:
    """Line items pivoted, one row per item number; a second value for the same field starts another row with the
    same number instead of replacing the first."""
    items: dict[int, list[dict[str, str]]] = {}
    for f in doc.fields:
        if f.item is None:
            continue
        rows = items.setdefault(f.item, [])
        row = next((r for r in rows if f.name not in r), None)
        if row is None:
            rows.append(row := {})
        row[f.name] = f.value
    return [(n, row) for n in sorted(items) for row in items[n]]


def _workbook(docs: list[DocumentRow], columns: tuple[str, ...], rows: list[dict[str, Any]], lead: bool) -> bytes:
    """Sheet "fields": one row per value. Sheet "items": line items. With `lead`, rows start with their document."""
    import xlsxwriter

    buf = io.BytesIO()
    book = xlsxwriter.Workbook(buf, {"in_memory": True})
    sheet = book.add_worksheet("fields")
    _write_row(sheet, 0, list(columns))
    for i, r in enumerate(rows, 1):
        _write_row(sheet, i, [r[c] for c in columns])
    items = [([d.id, d.filename] if lead else [], n, vals) for d in docs for n, vals in _item_rows(d)]
    if items:
        names = list(dict.fromkeys(f.name for d in docs for f in d.fields if f.item is not None))
        sheet = book.add_worksheet("items")
        _write_row(sheet, 0, [*(MANY_COLUMNS[:2] if lead else ()), "item", *names])
        for i, (first, n, vals) in enumerate(items, 1):
            _write_row(sheet, i, [*first, n, *[vals.get(c, "") for c in names]])
    book.close()
    return buf.getvalue()


def to_xlsx(doc: DocumentRow) -> bytes:
    return _workbook([doc], COLUMNS, _rows(doc), lead=False)


# Several documents in one file: the same rows, each led by the document it came from.
MANY_COLUMNS = ("document", "filename", *COLUMNS)


def _many_rows(docs: list[DocumentRow]) -> list[dict[str, Any]]:
    return [{"document": d.id, "filename": d.filename} | r for d in docs for r in _rows(d)]


def many_json(docs: list[DocumentRow]) -> bytes:
    return json.dumps([_json(d) for d in docs], ensure_ascii=False, indent=2).encode("utf-8")


def many_csv(docs: list[DocumentRow]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=MANY_COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in _many_rows(docs):
        w.writerow({k: _safe(v) for k, v in r.items()})
    return ("﻿" + buf.getvalue()).encode("utf-8")


def many_xlsx(docs: list[DocumentRow]) -> bytes:
    return _workbook(docs, MANY_COLUMNS, _many_rows(docs), lead=True)


FORMATS = {
    "json": (to_json, "application/json"),
    "csv": (to_csv, "text/csv; charset=utf-8"),
    "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}

MANY_FORMATS = {
    "json": (many_json, FORMATS["json"][1]),
    "csv": (many_csv, FORMATS["csv"][1]),
    "xlsx": (many_xlsx, FORMATS["xlsx"][1]),
}
