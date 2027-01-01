"""Turn a PDF or image into page images and cited-able words.

Born-digital PDF pages use their text layer; scanned pages and images go through OCR. Everything ends up in the same
pixel space as the rendered page image, because that image is what the reader model and the reviewer both look at.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageOps

from citefield.geometry import Box
from citefield.ingest.models import Document, Page, Word, WordSource

log = logging.getLogger("citefield")

PDF_SCALE = 2.0  # 144 dpi; S1 measured FATURA at this resolution with 100% location
MIN_TEXT_WORDS = 3
MAX_CID_SHARE = 0.2  # "(cid:12)" words mean the text layer has no usable font encoding
STAMP_WORDS = 20  # fewer text words than this over a page-size image: a scan with a stamp, not a text page
SCAN_SHARE = 0.5
MAX_PAGES = 50
MAX_PAGE_PIXELS = 25_000_000  # a page is rendered smaller rather than larger than this (A0 at 144 dpi is 32M)
MAX_IMAGE_PIXELS = 100_000_000  # a few kilobytes can unpack to gigabytes; checked before decoding

_pdfium = threading.Lock()  # PDFium is not thread-safe; the worker and requests may read documents at the same time


class DocumentError(ValueError):
    """The file cannot be read; the message is written for the person who uploaded it."""


def max_pages() -> int:
    value = os.environ.get("CITEFIELD_MAX_PAGES", "")
    return int(value) if value.isdecimal() and int(value) > 0 else MAX_PAGES


@dataclass(frozen=True)
class RawWord:
    text: str
    box: Box
    confidence: float = 1.0


OcrEngine = Callable[[bytes], list[RawWord]]


def read_document(data: bytes, *, ocr: OcrEngine | None = None, force_ocr: bool = False) -> Document:
    if ocr is None:
        from citefield.ingest.ocr import rapidocr_words

        ocr = rapidocr_words
    pairs = _pdf_pages(data, ocr, force_ocr) if data[:5] == b"%PDF-" else _image_pages(data, ocr)
    return Document(hashlib.sha256(data).hexdigest(), _assign_ids(pairs))


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _check_page_count(n: int) -> None:
    if n == 0:
        raise DocumentError("The file has no pages.")
    if n > max_pages():
        raise DocumentError(
            f"The file has {n} pages; the limit is {max_pages()}. Split it, or raise CITEFIELD_MAX_PAGES."
        )


def _image_pages(data: bytes, ocr: OcrEngine) -> list[tuple[Page, list[RawWord]]]:
    out = []
    try:
        with Image.open(io.BytesIO(data)) as im:
            # every page of a scanned TIFF; other formats' extra frames are animations or thumbnails
            count = int(getattr(im, "n_frames", 1)) if im.format == "TIFF" else 1
            _check_page_count(count)
            for i in range(count):
                if count > 1:
                    im.seek(i)
                if im.width * im.height > MAX_IMAGE_PIXELS:
                    raise DocumentError(
                        f"The image is {im.width} x {im.height} pixels; the limit is "
                        f"{MAX_IMAGE_PIXELS // 1_000_000} megapixels."
                    )
                out.append(_flat(ImageOps.exif_transpose(im)))  # phone photos carry rotation in EXIF
    except DocumentError:
        raise
    except Image.DecompressionBombError:
        raise DocumentError(f"The image is larger than {MAX_IMAGE_PIXELS // 1_000_000} megapixels.") from None
    except Exception as e:  # Pillow raises many types on broken data (OSError, SyntaxError, struct.error, ...)
        raise DocumentError(f"The image is damaged or not supported ({e}).") from e
    pages = []
    for i, page in enumerate(out):
        png = _png(page)
        pages.append((Page(i, page.width, page.height, png, "ocr"), ocr(png)))
    return pages


def _flat(im: Image.Image) -> Image.Image:
    """RGB as a viewer shows it: transparency on white (not black, which hides black text), 16-bit scans scaled."""
    if im.mode.startswith("I;16"):
        im = im.convert("I").point(lambda v: v / 256).convert("L")
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        rgba = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    return im.convert("RGB")


def _open_pdf(data: bytes) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise DocumentError("The PDF is protected with a password. Save a copy without one and upload that.") from e
        raise DocumentError("The PDF is damaged or incomplete and cannot be opened.") from e


def _pdf_pages(data: bytes, ocr: OcrEngine, force_ocr: bool) -> list[tuple[Page, list[RawWord]]]:
    out = []
    with _pdfium:
        doc = _open_pdf(data)
        try:
            _check_page_count(len(doc))
            rendered = []
            for page in doc:
                width, height = page.get_size()
                scale = min(PDF_SCALE, (MAX_PAGE_PIXELS / max(width * height, 1.0)) ** 0.5)
                im = page.render(scale=scale).to_pil().convert("RGB")
                rendered.append((_png(im), im.width, im.height, scale, page.get_rotation(), _visible(page)))
        except pdfium.PdfiumError as e:
            raise DocumentError("A page of the PDF is damaged and cannot be shown.") from e
        finally:
            doc.close()
    layers: list[list[RawWord]] = [[] for _ in rendered]
    if not force_ocr:
        try:
            with pdfplumber.open(io.BytesIO(data)) as plumber:
                for i, (_, _, _, scale, rotation, crop) in enumerate(rendered):
                    layers[i] = _text_layer(plumber.pages[i], rotation, crop, scale)
        except Exception:  # the page images are fine; words come from OCR where the text layer cannot be read
            log.warning("the PDF's text layer cannot be read; using OCR", exc_info=True)
    for i, (png, width, height, *_) in enumerate(rendered):
        source: WordSource = "pdf" if layers[i] else "ocr"
        out.append((Page(i, width, height, png, source), layers[i] or ocr(png)))
    return out


def _visible(page: pdfium.PdfPage) -> tuple[Box, float]:
    """The part of the page that is rendered (crop box within media box, PDF coordinates) and the media box's top."""
    media, crop = page.get_mediabox(), page.get_cropbox()
    box = (max(media[0], crop[0]), max(media[1], crop[1]), min(media[2], crop[2]), min(media[3], crop[3]))
    return (box if box[0] < box[2] and box[1] < box[3] else media), media[3]


def _text_layer(page: pdfplumber.page.Page, rotation: int, visible: tuple[Box, float], scale: float) -> list[RawWord]:
    """Words from the PDF text layer, or [] when it should not be trusted. Rotated pages go to OCR: pdfplumber
    reports unrotated coordinates while the render is rotated, and v1 does not reconcile the two.

    The render shows the crop box, while pdfplumber measures from the media box: the difference is taken off, and
    words outside the visible page are left out, because nobody can check a value there."""
    if rotation:
        return []
    ws = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    if len(ws) < MIN_TEXT_WORDS or sum("(cid:" in w["text"] for w in ws) > MAX_CID_SHARE * len(ws):
        return []
    if len(ws) < STAMP_WORDS and any(_covers(im, page) for im in page.images):
        return []
    (left, bottom, right, top), media_top = visible
    dx, dy = left, float(page.bbox[1]) + media_top - top  # x is in PDF coordinates, y counts down from bbox[1]
    out = []
    for w in ws:
        x0, y0, x1, y1 = w["x0"] - dx, w["top"] - dy, w["x1"] - dx, w["bottom"] - dy
        if 0 <= (x0 + x1) / 2 <= right - left and 0 <= (y0 + y1) / 2 <= top - bottom:
            out.append(RawWord(w["text"], (x0 * scale, y0 * scale, x1 * scale, y1 * scale)))
    return out


def _covers(image: dict[str, Any], page: pdfplumber.page.Page) -> bool:
    area = float(page.width) * float(page.height)
    return bool(area) and (image["x1"] - image["x0"]) * (image["bottom"] - image["top"]) > SCAN_SHARE * area


def _group_lines(boxes: Sequence[Box]) -> list[int]:
    """Words whose vertical centres sit within half a word height of a line's centre share that line. Used for both
    sources: OCR detection boxes split one printed row (item name and price come back as separate detections), and
    K-Satır needs the printed row."""
    order = sorted(range(len(boxes)), key=lambda i: (boxes[i][1] + boxes[i][3]) / 2)
    line_of = [0] * len(boxes)
    line, centre, height = -1, float("-inf"), 0.0
    for i in order:
        b = boxes[i]
        c, h = (b[1] + b[3]) / 2, b[3] - b[1]
        if abs(c - centre) > max(height, h) / 2:
            line, centre, height = line + 1, c, h
        line_of[i] = line
    return line_of


def _assign_ids(pairs: list[tuple[Page, list[RawWord]]]) -> list[Page]:
    """Number words and lines across the whole document in reading order: page, line top to bottom, left to right."""
    next_id = next_line = 0
    for page, raw in pairs:
        lines = _group_lines([r.box for r in raw])  # already numbered top to bottom
        for k in sorted(range(len(raw)), key=lambda k: (lines[k], raw[k].box[0])):
            r = raw[k]
            page.words.append(Word(next_id, r.text, r.box, page.index, next_line + lines[k], page.source, r.confidence))
            next_id += 1
        next_line += max(lines, default=-1) + 1
    return [p for p, _ in pairs]
