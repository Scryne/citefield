import io
import struct
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product

import pytest
from PIL import Image
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from citefield.eval.metrics import CENTER_MARGIN
from citefield.eval.synthpdf import make_pdf
from citefield.geometry import center_inside, union
from citefield.ingest import read_document
from citefield.ingest.cache import read_cached
from citefield.ingest.reader import DocumentError, RawWord, _group_lines

VOCAB = ["Invoice", "No:", "INV-0042", "Total", "$1,234.50", "22-Apr-2018", "Due", "Date", "27AAAPL1234C1ZV", "Qty"]


class FakeOcr:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, png: bytes) -> list[RawWord]:
        self.calls += 1
        return [RawWord("TOTAL", (10, 50, 60, 70), 0.9), RawWord("45,500", (80, 52, 140, 71), 0.8)]


def _png(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_text_layer_words_match_what_was_drawn():
    pdf, gold = make_pdf(VOCAB, seed=3)
    ocr = FakeOcr()
    doc = read_document(pdf, ocr=ocr)
    assert ocr.calls == 0 and doc.pages[0].source == "pdf"
    assert Counter(w.text for w in doc.words) == Counter(g.text for g in gold)
    for g in gold:
        assert any(w.text == g.text and center_inside(w.box, g.box, CENTER_MARGIN) for w in doc.words), g
        # exact, not just overlapping: left, right and baseline-side edges agree. The top differs by convention only
        # (pdfplumber spans the full font size above the baseline, the generator uses the font's real ascent).
        assert any(
            w.text == g.text
            and abs(w.box[0] - g.box[0]) < 1
            and abs(w.box[2] - g.box[2]) < 1
            and abs(w.box[3] - g.box[3]) < 2
            for w in doc.words
        ), g


def test_measurement_is_not_trivially_true():
    """Shifting the gold boxes by a line height must break the location check used above."""
    pdf, gold = make_pdf(VOCAB, seed=3)
    words = read_document(pdf, ocr=FakeOcr()).words
    shifted = [(g.text, (g.box[0], g.box[1] + 40, g.box[2], g.box[3] + 40)) for g in gold]
    located = sum(any(w.text == t and center_inside(w.box, b, CENTER_MARGIN) for w in words) for t, b in shifted)
    assert located < len(gold) / 2


def test_force_ocr_and_scanned_pdf_use_ocr():
    pdf, _ = make_pdf(VOCAB, seed=1)
    ocr = FakeOcr()
    assert read_document(pdf, ocr=ocr, force_ocr=True).pages[0].source == "ocr" and ocr.calls == 1

    buf = io.BytesIO()
    Image.new("RGB", (600, 800), "white").save(buf, format="PDF")  # image only, no text layer
    doc = read_document(buf.getvalue(), ocr=ocr)
    assert doc.pages[0].source == "ocr" and ocr.calls == 2 and [w.text for w in doc.words] == ["TOTAL", "45,500"]


def test_image_exif_rotation_is_applied():
    im = Image.new("RGB", (300, 100), "white")
    exif = im.getexif()
    exif[0x0112] = 6  # rotate 90 degrees on display
    buf = io.BytesIO()
    im.save(buf, format="JPEG", exif=exif)
    page = read_document(buf.getvalue(), ocr=FakeOcr()).pages[0]
    assert (page.width, page.height) == (100, 300)


def test_ids_and_lines_run_across_pages_in_reading_order():
    buf = io.BytesIO()
    c = Canvas(buf)
    c.drawString(100, 700, "first line here")
    c.drawString(100, 600, "second")
    c.showPage()
    c.drawString(100, 700, "third page line")
    c.save()
    words = read_document(buf.getvalue(), ocr=FakeOcr()).words
    assert [w.id for w in words] == list(range(len(words)))
    assert [w.text for w in words] == ["first", "line", "here", "second", "third", "page", "line"]
    assert [w.line for w in words] == [0, 0, 0, 1, 2, 2, 2]
    assert [w.page for w in words] == [0, 0, 0, 0, 1, 1, 1]


def test_group_lines_joins_a_printed_row_and_splits_rows():
    # item name and price detected separately, slightly offset and of different height: one printed row
    boxes = [(10, 100, 120, 118), (300, 103, 360, 119), (10, 140, 80, 158)]
    assert _group_lines(boxes) == [0, 0, 1]


def test_real_ocr_reads_a_rendered_page():
    pdf, gold = make_pdf(VOCAB, seed=5)
    doc = read_document(pdf, force_ocr=True)
    found = sum(any(w.text == g.text for w in doc.words) for g in gold)
    assert found / len(gold) > 0.9


def test_words_within_a_line_are_ordered_left_to_right():
    class Reversed(FakeOcr):
        def __call__(self, png: bytes) -> list[RawWord]:
            return [RawWord("45,500", (80, 52, 140, 71)), RawWord("TOTAL", (10, 50, 60, 70))]

    assert [w.text for w in read_document(_png(200, 100), ocr=Reversed()).words] == ["TOTAL", "45,500"]


def test_rotated_pdf_page_goes_to_ocr():
    buf = io.BytesIO()
    c = Canvas(buf)
    c.setPageRotation(90)
    c.drawString(100, 700, "rotated page text here")
    c.save()
    ocr = FakeOcr()
    assert read_document(buf.getvalue(), ocr=ocr).pages[0].source == "ocr" and ocr.calls == 1


def test_cache_returns_the_same_document_without_reading_again(tmp_path):
    from citefield.ingest.cache import read_cached

    pdf, _ = make_pdf(VOCAB, seed=2)
    ocr = FakeOcr()
    first = read_cached(pdf, tmp_path, ocr=ocr, force_ocr=True)
    second = read_cached(pdf, tmp_path, ocr=ocr, force_ocr=True)
    assert ocr.calls == 1
    assert second.words == first.words and second.pages[0].image == first.pages[0].image
    assert read_cached(pdf, tmp_path, ocr=ocr).pages[0].source == "pdf"  # forced OCR is cached separately


def _pdf(draw, size=(400, 400), pages=1):
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=size)
    for _ in range(pages):
        draw(c)
        c.showPage()
    c.save()
    return buf.getvalue()


def _ink(page):
    im = Image.open(io.BytesIO(page.image)).convert("L").point(lambda v: 255 if v < 128 else 0)
    return im.getbbox()


@pytest.mark.parametrize("media", [b"[ 0 0 400 400 ]", b"[ -50 -40 380 390 ]"])
@pytest.mark.parametrize("crop", [b"[ 100 100 300 300 ]", b"[ 100 100 900 900 ]"])
def test_boxes_sit_on_the_ink_of_a_cropped_page(media, crop):
    def draw(c):
        c.setCropBox((100, 100, 300, 300))
        c.drawString(120, 250, "one two three four")
        c.drawString(5, 5, "outside")  # not visible, so not citable

    pdf = _pdf(draw).replace(b"/MediaBox [ 0 0 400 400 ]", b"/MediaBox " + media)
    page = read_document(pdf.replace(b"/CropBox [ 100 100 300 300 ]", b"/CropBox " + crop), ocr=FakeOcr()).pages[0]
    assert page.source == "pdf" and [w.text for w in page.words] == ["one", "two", "three", "four"]
    x0, y0, x1, y1 = union([w.box for w in page.words])
    ink = _ink(page)
    assert abs(x0 - ink[0]) < 3 and abs(x1 - ink[2]) < 3 and y0 - 2 <= ink[1] and ink[3] <= y1 + 2 and y1 - y0 < 30


def test_every_page_of_a_tiff_is_read():
    buf = io.BytesIO()
    first, *rest = [Image.new("RGB", (60 + i, 40), "white") for i in range(3)]
    first.save(buf, format="TIFF", save_all=True, append_images=rest)
    doc = read_document(buf.getvalue(), ocr=FakeOcr())
    assert [p.width for p in doc.pages] == [60, 61, 62] and [p.index for p in doc.pages] == [0, 1, 2]
    assert len({w.id for w in doc.words}) == 6


def test_transparent_images_are_shown_on_white_and_16_bit_scans_keep_their_tones():
    im = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    im.paste((0, 0, 0, 255), (10, 10, 20, 20))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    assert _ink(read_document(buf.getvalue(), ocr=FakeOcr()).pages[0]) == (10, 10, 20, 20)
    im = Image.new("I;16", (40, 40), 60000)
    for x, y in product(range(10, 20), repeat=2):  # paste() does not handle 16-bit values
        im.putpixel((x, y), 1000)
    buf = io.BytesIO()
    im.save(buf, format="TIFF")
    assert _ink(read_document(buf.getvalue(), ocr=FakeOcr()).pages[0]) == (10, 10, 20, 20)


def test_a_scan_with_a_digital_stamp_is_read_with_ocr():
    photo = ImageReader(Image.new("RGB", (50, 50), "white"))

    def scan(c):
        c.drawImage(photo, 0, 0, 400, 400)
        c.drawString(20, 380, "Received 12 May 2026 Accounting")

    def letter(c):  # the same words without a scan behind them
        c.drawString(20, 380, "Received 12 May 2026 Accounting")

    assert read_document(_pdf(scan), ocr=FakeOcr()).pages[0].source == "ocr"
    assert read_document(_pdf(letter), ocr=FakeOcr()).pages[0].source == "pdf"


def test_unreadable_files_say_why(monkeypatch):
    good = _pdf(lambda c: c.drawString(20, 380, "one two three"), pages=3)
    buf = io.BytesIO()
    c = Canvas(buf, encrypt=StandardEncryption("user", "owner"))
    c.drawString(20, 380, "secret")
    c.save()
    png = _png(4, 4)

    def claims(side):  # a tiny file whose header announces a huge image
        header = b"IHDR" + struct.pack(">II", side, side) + png[24:29]
        return png[:12] + header + struct.pack(">I", zlib.crc32(header)) + png[33:]

    for data, message in (
        (buf.getvalue(), "password"),
        (b"%PDF-1.4 broken", "damaged"),
        (good[: len(good) // 3], "damaged"),
        (png[:30], "damaged"),
        (claims(60_000), "megapixels"),
        (claims(11_000), "megapixels"),
    ):
        with pytest.raises(DocumentError, match=message):
            read_document(data, ocr=FakeOcr())
    monkeypatch.setenv("CITEFIELD_MAX_PAGES", "2")
    with pytest.raises(DocumentError, match="3 pages; the limit is 2"):
        read_document(good, ocr=FakeOcr())


def test_a_wall_sized_page_is_rendered_smaller_with_boxes_to_match():
    pdf = _pdf(lambda c: (c.setFont("Helvetica", 300), c.drawString(1000, 5000, "one two three")), size=(14000, 14000))
    page = read_document(pdf, ocr=FakeOcr()).pages[0]
    assert page.width * page.height <= 25_100_000
    ink, box = _ink(page), union([w.box for w in page.words])
    assert abs(ink[0] - box[0]) < 15 and abs(ink[2] - box[2]) < 15 and box[1] <= ink[1] and ink[3] <= box[3] + 2


def test_documents_can_be_read_from_several_threads():
    pdfs = [_pdf(lambda c, i=i: c.drawString(20, 380, f"one two three {i}"), pages=4) for i in range(8)]
    with ThreadPoolExecutor(4) as pool:
        docs = list(pool.map(lambda d: read_document(d, ocr=FakeOcr()), pdfs * 3))
    assert [d.words[3].text for d in docs] == [str(i) for i in range(8)] * 3


def test_a_damaged_or_outdated_cache_entry_is_read_again(tmp_path, monkeypatch):
    ocr = FakeOcr()
    png = _png(50, 50)
    first = read_cached(png, tmp_path, ocr=ocr)
    assert read_cached(png, tmp_path, ocr=ocr) == first and ocr.calls == 1
    (entry,) = tmp_path.iterdir()
    (entry / "words.json").write_text('{"format": 2, "pa', "utf-8")  # the process died while writing
    assert read_cached(png, tmp_path, ocr=ocr) == first and ocr.calls == 2
    (entry / "page-0.png").unlink()
    assert read_cached(png, tmp_path, ocr=ocr) == first and ocr.calls == 3
    monkeypatch.setattr("citefield.ingest.cache._ocr_version", lambda: "99")
    assert read_cached(png, tmp_path, ocr=ocr) == first and ocr.calls == 4
    assert [p.name for p in tmp_path.iterdir()] == [entry.name]  # no temporary folders left
