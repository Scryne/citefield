from citefield.extract import Extracted, Extraction
from citefield.schema import load, parse
from citefield.verify import omitted, same_value, trigger, verify

RECEIPT = load("receipt")


def E(field, value, item=None, *, confidence=0.99, evidence=(), citation="exact"):
    ev = tuple(evidence) or (hash((field, value, item)) % 10**6 + 10**6,)  # distinct words unless given
    return Extracted(field, value, item, confidence, ev, ev, citation, (0, 0, 1, 1), 0)


def clean_receipt():
    return [
        E("item.name", "LATTE", 1),
        E("item.total", "4.50", 1),
        E("item.name", "MUFFIN", 2),
        E("item.total", "3.00", 2),
        E("subtotal", "7.50"),
        E("tax", "0.60"),
        E("total", "8.10"),
        E("tendered", "10.00"),
        E("change", "1.90"),
    ]


def second_of(fields):
    return [Extracted(f.field, f.value, f.item) for f in fields]


def test_a_consistent_receipt_is_approved_automatically():
    fields = clean_receipt()
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert [d.status for d in v.decisions] == ["auto"] * len(fields), [d.reasons for d in v.decisions]
    assert {r.outcome for r in v.rules} == {"holds", "skipped"}  # product skipped: no quantities printed
    assert v.auto_share == 1.0 and v.possibly_missed == []


def test_second_read_disagreement_sends_only_that_field_to_review():
    fields = clean_receipt()
    second = second_of(fields)
    second[6] = Extracted("total", "8.70")  # image-only read sees 8.70
    v = verify(Extraction(fields, second), RECEIPT)
    assert v.decisions[6].status == "review" and "second read" in v.decisions[6].reasons[0]
    assert sum(d.status == "review" for d in v.decisions) == 1
    assert [m.value for m in v.possibly_missed] == ["8.70"]


def test_amounts_agree_across_formats():
    assert same_value("amount", "12.00", "12") and same_value("amount", "Rp 23.000", "23,000")
    assert not same_value("amount", "12.00", "12.80")
    assert same_value("count", "1x", "1") and same_value("text", "Ice Tea", "ICE TEA")


def test_failed_sum_flags_every_field_in_it():
    fields = clean_receipt()
    fields[3] = E("item.total", "3.50", 2)  # misread: items now add up to 8.00, not 7.50
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    flagged = {fields[i].field + str(fields[i].item) for i, d in enumerate(v.decisions) if d.status == "review"}
    assert flagged == {"item.total1", "item.total2", "subtotalNone"}
    assert any(r.outcome == "fails" and r.detail == "8 ≠ 7.5" for r in v.rules)


def test_change_rule_and_tolerance():
    fields = clean_receipt()
    fields[8] = E("change", "1.91")  # 10.00 - 8.10 = 1.90; off by a cent is within tolerance
    assert all(d.status == "auto" for d in verify(Extraction(fields, second_of(fields)), RECEIPT).decisions)
    fields[8] = E("change", "1.99")
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert v.decisions[8].status == "review" and v.decisions[7].status == "review"


def test_product_rule_per_item():
    fields = [
        E("item.name", "TEA", 1),
        E("item.quantity", "2", 1),
        E("item.unit_price", "2.25", 1),
        E("item.total", "4.60", 1),
    ]
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert [d.status for d in v.decisions] == ["auto", "review", "review", "review"]


def test_low_confidence_and_citation_triggers():
    fields = [
        E("total", "8.10", confidence=0.5),
        E("subtotal", "7.50", citation="outside"),
        E("tax", "0.60", citation="missing"),
        E("merchant", "COFFEE HOUSE", citation="partial"),
        E("tendered", "10.00", confidence=None),
    ]
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    reasons = [" | ".join(d.reasons) for d in v.decisions]
    assert "confidence 0.50" in reasons[0]
    assert "do not contain" in reasons[1] and "no words cited" in reasons[2] and "only part" in reasons[3]
    assert v.decisions[4].status == "auto"  # no confidence given is not a reason by itself


def test_the_same_words_cited_for_two_roles():
    """S2b: the card payment cited both as card amount and as cash tendered."""
    fields = clean_receipt()
    fields[7] = E("tendered", "8.10", evidence=[42])
    fields[6] = E("total", "8.10", evidence=[42])
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert "also cited as tendered" in " ".join(v.decisions[6].reasons)
    assert "also cited as total" in " ".join(v.decisions[7].reasons)


def test_missing_second_read_reviews_everything():
    fields = clean_receipt()
    v = verify(Extraction(fields, []), RECEIPT)
    assert all(d.status == "review" for d in v.decisions)


def test_check_digit():
    schema = parse({"fields": [{"name": "iban", "kind": "id", "check": "iban"}]})
    good = [E("iban", "GB82 WEST 1234 5698 7654 32")]
    bad = [E("iban", "GB82 WEST 1234 5698 7654 33")]
    assert verify(Extraction(good, second_of(good)), schema).decisions[0].status == "auto"
    assert "IBAN check digit" in verify(Extraction(bad, second_of(bad)), schema).decisions[0].reasons[0]


def test_a_rule_without_its_first_term_is_skipped_not_failed():
    fields = [f for f in clean_receipt() if f.field != "subtotal"]  # tax alone must not be compared with total
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert all(d.status == "auto" for d in v.decisions), [d.reasons for d in v.decisions]
    assert any(r.rule.startswith("subtotal + tax") and r.outcome == "skipped" for r in v.rules)


def test_a_printed_service_charge_counts_toward_the_total():
    """CORD validation 41 (2026-11-25): 2,000,000 + tax 212,460 + service 140,000 = 2,352,460. Without a service field
    the rule failed and sent all four amounts to review on every receipt with a service charge."""
    fields = [
        E("item.name", "SOGOGI JAPCHAE", 1),
        E("item.total", "2,000,000", 1),
        E("subtotal", "2,000,000"),
        E("service", "140,000"),
        E("tax", "212,460"),
        E("total", "2,352,460"),
    ]
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    add = next(r for r in v.rules if r.rule.startswith("subtotal + tax"))
    assert add.outcome == "holds" and "service" in add.rule
    assert [d.status for d in v.decisions] == ["auto"] * len(fields), [d.reasons for d in v.decisions]


def test_tax_inclusive_line_prices_may_add_up_to_the_total():
    """CORD: line prices include tax, the subtotal is printed before tax."""
    fields = [
        E("item.name", "TEA", 1),
        E("item.total", "11,000", 1),
        E("subtotal", "10,000"),
        E("tax", "1,000"),
        E("total", "11,000"),
    ]
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    assert all(d.status == "auto" for d in v.decisions), [d.reasons for d in v.decisions]


def test_a_symbol_cited_from_inside_a_price_is_not_a_collision():
    schema = load("invoice")
    fields = [
        E("currency", "$", evidence=[7]),
        E("line.description", "Tea", 1),
        E("line.unit_price", "$33.10", 1, evidence=[7]),
    ]
    v = verify(Extraction(fields, second_of(fields)), schema)
    assert all(d.status == "auto" for d in v.decisions), [d.reasons for d in v.decisions]


def test_a_failing_rule_reads_with_grouped_numbers():
    """CORD validation 41: 7 x 105,000 against a printed line total of 105,000 read "735000 != 105000"."""
    fields = [
        E("item.name", "GONG GIBAB", 1),
        E("item.quantity", "7", 1),
        E("item.unit_price", "105,000", 1),
        E("item.total", "105,000", 1),
    ]
    v = verify(Extraction(fields, second_of(fields)), RECEIPT)
    failed = [r for r in v.rules if r.outcome == "fails"]
    assert [r.detail for r in failed] == ["735,000 ≠ 105,000"] and "×" in failed[0].rule
    assert any("does not hold (735,000 ≠ 105,000)" in x for x in v.decisions[1].reasons)


def test_values_the_second_read_reads_differently():
    assert not same_value("count", "1,000", "1") and same_value("count", "1,000", "1.000")
    assert not same_value("amount", "-3.00", "3.00") and not same_value("amount", "TOTAL", "TOTAL")
    assert not same_value("text", "ŞOK", "ÇOK") and not same_value("text", "Москва", "Казань")
    assert not same_value("text", "1.5 L", "15 L") and same_value("text", "1,5 L", "1.5 l")
    assert not same_value("date", "11/1/2024", "1/11/2024") and same_value("date", "01/11/2024", "1/11/2024") is False


def _verify(fields, second=None, schema=RECEIPT):
    return verify(Extraction(fields, second_of(fields) if second is None else second), schema)


def test_a_misread_does_not_pass_because_the_total_is_large():
    v = _verify([E("subtotal", "100,000.00"), E("total", "100,049.00")])
    assert [d.status for d in v.decisions] == ["review", "review"]
    # rounding of the last printed digit is still fine
    v = _verify([E("subtotal", "7.50"), E("tax", "0.60"), E("total", "8.11")])
    assert {d.status for d in v.decisions} == {"auto"}


def test_a_second_different_total_is_not_covered_by_the_first():
    v = _verify([E("subtotal", "7.50"), E("total", "7.50"), E("total", "9.99")])
    assert [d.status for d in v.decisions] == ["auto", "auto", "review"]


def test_skipped_arithmetic_says_what_was_not_read():
    v = _verify([E("total", "TBD")], [])
    assert v.decisions[0].status == "review"  # unreadable, not "passed"
    assert all(r.outcome == "skipped" and r.detail for r in v.rules)
    assert any("not read: subtotal" in r.detail for r in v.rules)


def test_a_discount_counts_the_same_with_and_without_its_minus():
    for printed in ("1.00", "-1.00", "(1.00)"):
        fields = [E("subtotal", "7.50"), E("discount", printed), E("total", "6.50")]
        assert {d.status for d in _verify(fields).decisions} == {"auto"}, printed


def test_one_printed_value_given_to_two_line_items_goes_to_review():
    fields = [E("item.total", "4.50", 1, evidence=(7,)), E("item.total", "4.50", 2, evidence=(7,))]
    v = _verify(fields)
    assert [d.status for d in v.decisions] == ["review", "review"]
    assert "of item 2" in v.decisions[0].reasons[0] and trigger(v.decisions[0].reasons[0]) == "collision"


def test_a_line_item_value_without_a_number_goes_to_review():
    v = _verify([E("item.total", "4.50")])
    assert v.decisions[0].status == "review" and trigger(v.decisions[0].reasons[0]) == "line_item"


def test_a_value_only_the_second_read_found_has_to_be_reviewed():
    fields = [E("merchant", "X")]
    v = _verify(fields, [Extracted("merchant", "X"), Extracted("total", "7.50")])
    ((missed, decision),) = omitted(v, fields)
    assert missed.value == "7.50" and decision.status == "review"
    # a disagreement is the second opinion on a value already in review, not a missing value
    fields = [E("total", "7.50")]
    assert omitted(_verify(fields, [Extracted("total", "7.80")]), fields) == []


def test_every_reason_has_a_trigger():
    assert trigger("something nobody listed") == "rule"
