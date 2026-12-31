import json
from dataclasses import replace

import pytest

from citefield.extract import (
    UnreadableAnswer,
    build,
    cite_check,
    extract,
    output_schema,
    parse_fields,
    primary_prompt,
    read_fields,
)
from citefield.ingest.models import Document, Page, Word
from citefield.providers import ReadResult
from citefield.schema import load, parse

SCHEMA = load("receipt")

# A receipt laid out as OCR would see it: one printed row per line number.
ROWS = [
    ["COFFEE", "HOUSE"],  # 0
    ["1", "LATTE", "4.50"],  # 1
    ["1", "MUFFIN", "3.00"],  # 2
    ["2", "TEA", "4.50"],  # 3   repeats 4.50 on purpose
    ["TOTAL", "12.00"],  # 4
]


def _doc() -> Document:
    words, i = [], 0
    for line, row in enumerate(ROWS):
        x = 10.0
        for text in row:
            words.append(Word(i, text, (x, line * 30.0, x + 10 * len(text), line * 30.0 + 20), 0, line, "ocr"))
            x += 10 * len(text) + 15
            i += 1
    return Document("sha", [Page(0, 400, 200, b"png", "ocr", words)])


DOC = _doc()
ID = {(w.line, w.text): w.id for w in DOC.words}


def f(field, value, ids=(), item=None, confidence=0.9):
    return {"field": field, "value": value, "word_ids": list(ids), "item": item, "confidence": confidence}


def test_citation_drops_the_caption_and_boxes_the_value():
    (total,), _ = build([f("total", "12.00", [ID[4, "TOTAL"], ID[4, "12.00"]])], SCHEMA, DOC)
    assert total.citation == "exact" and total.evidence == (ID[4, "12.00"],)
    assert total.box == next(w.box for w in DOC.words if w.id == ID[4, "12.00"])


def test_misread_citation_is_kept_but_marked_outside():
    """OCR read 12.00 but the model reports 12.80 from the image: S1 keeps the cited box, the flag goes to review."""
    (total,), _ = build([f("total", "12.80", [ID[4, "12.00"]])], SCHEMA, DOC)
    assert total.citation == "outside" and total.box is not None


def test_missing_and_unknown_ids_give_no_box():
    (a, b), _ = build([f("total", "12.00", []), f("subtotal", "12.00", [999])], SCHEMA, DOC)
    assert a.citation == b.citation == "missing" and a.box is None and b.box is None


def test_partial_citation():
    (m,), _ = build([f("merchant", "COFFEE HOUSE", [ID[0, "COFFEE"]])], SCHEMA, DOC)
    assert m.citation == "partial"


def test_type_gate_drops_a_caption_given_as_amount():
    out, dropped = build([f("total", "TOTAL", [ID[4, "TOTAL"]])], SCHEMA, DOC)
    assert out == [] and dropped == 1


def test_unknown_fields_and_empty_values_are_ignored():
    out, _ = build([f("nonsense", "1"), f("total", "  ")], SCHEMA, DOC)
    assert out == []


def test_parse_fields_survives_prose_and_a_second_block():
    text = 'Here you go:\n{"fields": [{"field": "total", "value": "1"}]}\nand {"fields": []}'
    assert parse_fields(text) == [{"field": "total", "value": "1"}]
    assert parse_fields("no json") == [] and parse_fields('{"other": 1}') == []


def test_ids_given_as_strings_are_accepted():
    (t,), _ = build([f("total", "12.00", [str(ID[4, "12.00"])])], SCHEMA, DOC)
    assert t.evidence == (ID[4, "12.00"],)


def test_prompt_lists_word_ids_by_printed_row_and_marks_item_fields():
    p = primary_prompt(SCHEMA, DOC)
    assert f"[{ID[1, '1']}]1 [{ID[1, 'LATTE']}]LATTE [{ID[1, '4.50']}]4.50" in p
    assert "item.total (amount: line total) [line item field" in p and "- total (amount: grand total)\n" in p


def test_output_schema_is_strict():
    s = output_schema(SCHEMA, cited=True)["properties"]["fields"]["items"]
    assert s["additionalProperties"] is False and set(s["required"]) == {
        "field",
        "value",
        "item",
        "word_ids",
        "confidence",
    }
    assert "word_ids" not in output_schema(SCHEMA, cited=False)["properties"]["fields"]["items"]["properties"]


class FakeProvider:
    name, model = "fake", "fake-1"

    def __init__(self):
        self.prompts = []

    def read(self, prompt, images, json_schema=None):
        self.prompts.append(prompt)
        if "OCR words" in prompt:
            body = {"fields": [f("total", "12.00", [ID[4, "12.00"]])]}
        else:
            body = {"fields": [{"field": "total", "value": "12.00", "item": None}]}
        return ReadResult(json.dumps(body), self.model, 100, 20)


def test_extract_runs_both_reads_and_the_second_has_no_ocr():
    p = FakeProvider()
    ex = extract(DOC, SCHEMA, p)
    assert len(ex.reads) == 2 and sum("OCR words" in q for q in p.prompts) == 1
    assert ex.fields[0].box is not None and ex.second[0].value == "12.00" and ex.second[0].box is None


class CutShortProvider(FakeProvider):
    """The main read ends mid-JSON, as Ollama did with a 4096-token window (2026-11-25)."""

    def read(self, prompt, images, json_schema=None):
        if "OCR words" in prompt:
            return ReadResult('{"fields": [{"field": "total", "value": "12.', self.model, 4000, 96)
        return super().read(prompt, images, json_schema)


def test_a_main_read_without_a_field_list_fails_instead_of_finishing_empty():
    with pytest.raises(UnreadableAnswer, match="no readable list of fields"):
        extract(DOC, SCHEMA, CutShortProvider())


def test_read_fields_tells_an_empty_list_from_no_list():
    assert read_fields('{"fields": []}') == [] and read_fields('{"fields": [{"field": "t"') is None


def test_schema_validation():
    with pytest.raises(ValueError, match="anchor"):
        parse({"fields": [{"name": "a", "group": "g"}]})
    with pytest.raises(ValueError, match="kind"):
        parse({"fields": [{"name": "a", "kind": "money"}]})
    with pytest.raises(ValueError, match="unique"):
        parse({"fields": [{"name": "a"}, {"name": "a"}]})
    for name in ("receipt", "invoice", "cord", "fatura"):
        assert load(name).fields


def test_caption_merged_into_the_value_word_counts_as_cited():
    words = [Word(0, "Change:9,000", (0, 0, 120, 20), 0, 0, "ocr"), Word(1, "152,000", (0, 30, 70, 50), 0, 1, "ocr")]
    doc = Document("sha", [Page(0, 200, 100, b"png", "ocr", words)])
    (change, price), _ = build([f("change", "9,000", [0]), f("item.total", "52,000", [1], item=1)], SCHEMA, doc)
    assert change.citation == "exact" and change.evidence == (0,)
    assert price.citation == "outside"  # a missing leading digit is a misread, not a caption


def _line(*texts, line=0, start=0):
    return [
        Word(start + i, t, (i * 50.0, line * 30.0, i * 50.0 + 40, line * 30.0 + 20), 0, line, "ocr")
        for i, t in enumerate(texts)
    ]


def _cite(kind, value, words, ids=None):
    by_id = {w.id: w for w in words}
    return cite_check(value, list(by_id) if ids is None else ids, by_id, kind)[1]


@pytest.mark.parametrize(
    "kind,printed,value,citation",
    [
        ("amount", ["1,234.50"], "1234.50", "exact"),  # the separator may be left out ...
        ("amount", ["1.234,50"], "1234.50", "exact"),
        ("amount", ["4,550"], "45.50", "outside"),  # ... but not moved
        ("amount", ["12.3450"], "1,234.50", "outside"),
        ("amount", ["1,234.50"], "234.50", "outside"),  # the end of a number is not a caption's value
        ("amount", ["9,000"], "000", "outside"),
        ("amount", ["4.50"], "50", "outside"),
        ("amount", ["-3.00"], "3.00", "outside"),
        ("amount", ["3.00"], "-3.00", "outside"),
        ("amount", ["Disc:-5.00"], "5.00", "outside"),
        ("amount", ["Disc:-5.00"], "-5.00", "exact"),
        ("amount", ["(3.00)"], "-3.00", "exact"),
        ("amount", ["-", "3.00"], "-3.00", "exact"),
        ("amount", ["-$3.00"], "-3.00", "exact"),
        ("amount", ["$33.10"], "33.10", "exact"),
        ("amount", ["Rp", "45.500"], "Rp 45.500", "exact"),
        ("amount", ["45", "00"], "45.00", "outside"),  # digits of two different words
        ("amount", ["1", "234,50"], "1 234,50", "exact"),  # a printed thousands space
        ("count", ["1,000"], "1000", "outside"),
        ("count", ["2x"], "2", "outside"),
        ("date", ["11/1/2024"], "1/11/2024", "outside"),
        ("date", ["01/11/2024"], "1/11/2024", "outside"),
        ("date", ["12", "March", "2026"], "12 March 2026", "exact"),
        ("text", ["ŞOK"], "ÇOK", "outside"),
        ("text", ["Москва"], "Казань", "outside"),
        ("text", ["Москва"], "МОСКВА", "exact"),
        ("text", ["1.5L"], "15L", "outside"),
        ("text", ["CAFE"], "Café", "exact"),  # OCR drops diacritics
    ],
)
def test_the_cited_words_must_say_the_value(kind, printed, value, citation):
    assert _cite(kind, value, _line(*printed)) == citation


def test_a_number_is_not_assembled_from_two_lines():
    words = [*_line("1"), *_line("234.50", line=1, start=1)]
    assert _cite("amount", "1 234.50", words) == "outside"


def test_a_minus_printed_as_its_own_word_is_found_without_being_cited():
    assert _cite("amount", "-3.00", _line("-", "3.00"), [1]) == "exact"


def test_evidence_on_two_pages_is_partial():
    a, b = _line("COFFEE", "HOUSE")
    assert _cite("text", "COFFEE HOUSE", [a, replace(b, page=1)]) == "partial"


def test_word_ids_in_any_shape():
    ids = [ID[0, "COFFEE"], ID[0, "HOUSE"]]
    for sent in (ids + ids, ", ".join(map(str, ids)), [str(i) for i in ids], [*ids, 99999, None, "x", True]):
        (m,), _ = build([f("merchant", "COFFEE HOUSE") | {"word_ids": sent}], SCHEMA, DOC)
        assert m.citation == "exact" and m.evidence == tuple(ids), sent
    (total,), _ = build([f("total", "12.00") | {"word_ids": ID[4, "12.00"]}], SCHEMA, DOC)
    assert total.citation == "exact"
    (total,), _ = build([f("total", "12.00") | {"word_ids": None}], SCHEMA, DOC)
    assert total.citation == "missing"


def test_garbled_answers_do_not_become_values():
    assert build([f("merchant", None, [0]), f("merchant", ["a"], [0]), f("merchant", True, [0])], SCHEMA, DOC)[0] == []
    (m,), _ = build([f("merchant", "COFFEE\ud800\x00", [0], confidence=float("nan"))], SCHEMA, DOC)
    assert m.value == "COFFEE?" and m.confidence is None
    m.value.encode("utf-8")
    values = [
        build([f("total", "12.00", confidence=c)], SCHEMA, DOC)[0][0].confidence for c in (95, "0.5", -1, 1e9, "x")
    ]
    assert values == [0.95, 0.5, None, None, None]
    items = [
        build([f("item.total", "4.50", item=i)], SCHEMA, DOC)[0][0].item for i in (3, "3", 3.0, 10**30, -1, "a", True)
    ]
    assert items == [3, 3, 3, None, None, None, None]


def test_an_empty_first_list_does_not_hide_the_real_one():
    assert read_fields('{"fields": []} then {"fields": [{"field": "total", "value": "1"}]}') == [
        {"field": "total", "value": "1"}
    ]
    assert read_fields('{"fields": []}') == [] and read_fields("sorry") is None
