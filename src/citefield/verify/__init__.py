"""Every extracted field is approved automatically or sent to review with its reasons (K-Güven, S2).

S2 could not show that a single confidence score separates right from wrong values, so there is no score here: a
field goes to review if any trigger fires, and the reviewer sees which ones did.

1. The second read (images only, no OCR words) disagrees or has no counterpart.
2. The model's own confidence is below the threshold.
3. An arithmetic rule the field takes part in does not hold, or its check digit fails.
4. The citation is missing, does not contain the value, or covers only part of it.
5. The same printed value is cited for two different fields (S2b: role confusion, e.g. card payment as cash), or for
   two line items.
6. A line item field has no item number, or its item has two values for a field the arithmetic uses once.

A value only the second read found is not in read 1's fields; `omitted` turns it into a value to review.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import product
from math import isqrt
from typing import Literal

from citefield.amounts import CHECKS, amount, counts
from citefield.extract import Extracted, Extraction
from citefield.schema import Rule, Schema
from citefield.text import digit_groups, exact_key, normalize

MIN_CONFIDENCE = 0.9

CITATION_REASON = {
    "missing": "no words cited for this value",
    "outside": "the cited words do not contain this value",
    "partial": "the cited words cover only part of this value",
}

TRIGGERS = (  # reason text -> trigger, most specific first
    ("is also cited as", "collision"),
    ("does not hold", "rule"),
    ("check digit", "rule"),
    ("line item", "line_item"),
    ("second read", "second_read"),
    ("confidence", "confidence"),
    ("cited", "citation"),
)


def trigger(reason: str) -> str:
    """The check that produced a review reason; the eval report and the overview count by it."""
    return next((t for key, t in TRIGGERS if key in reason), "rule")


@dataclass
class Decision:
    status: Literal["auto", "review"] = "auto"
    reasons: list[str] = field(default_factory=list)

    def flag(self, reason: str) -> None:
        self.status = "review"
        if reason not in self.reasons:
            self.reasons.append(reason)


@dataclass(frozen=True)
class RuleResult:
    rule: str
    outcome: Literal["holds", "fails", "skipped"]
    detail: str = ""


@dataclass
class Verdict:
    decisions: list[Decision]  # one per Extraction.fields entry
    rules: list[RuleResult]
    possibly_missed: list[Extracted]  # values only the second read found

    @property
    def auto_share(self) -> float:
        return sum(d.status == "auto" for d in self.decisions) / len(self.decisions) if self.decisions else 0.0


def same_value(kind: str, a: str, b: str) -> bool:
    """Two reads of the same printed value. Amounts compare as numbers ("12.00" == "12"), counts by what they can mean
    ("1,000" may be a thousand pieces or one kilogram, but is not "1"), dates by their numbers in order."""
    if kind == "amount":
        x, y = amount(a), amount(b)
        return x is not None and x == y
    if kind == "count":
        return bool(counts(a)) and counts(a) == counts(b)
    if kind == "date":
        return normalize(a) == normalize(b) and digit_groups(a) == digit_groups(b)
    if kind == "text":
        return exact_key(a) == exact_key(b)
    return normalize(a) == normalize(b)


def _pair_second(
    fields: list[Extracted], second: list[Extracted], schema: Schema
) -> tuple[list[bool], list[Extracted]]:
    """Match each read-1 field with an unused read-2 entry of the same field and value. Item numbers are ignored:
    for equal values the pairing order cannot change which fields stay unmatched."""
    used: set[int] = set()
    found = []
    for f in fields:
        kind = schema.kind_of(f.field)
        cands = [
            j
            for j, s in enumerate(second)
            if j not in used and s.field == f.field and same_value(kind, f.value, s.value)
        ]
        if cands:
            used.add(cands[0])
        found.append(bool(cands))
    return found, [s for j, s in enumerate(second) if j not in used]


def _tolerance(values: list[Decimal]) -> Decimal:
    """Printed amounts are rounded, so a sum may be off by the last printed digit (a cent, or 1 where no decimals are
    printed), a little more over many lines. It does not grow with the total: 100,049.00 is not 100,000.00."""
    places = min((int(v.as_tuple().exponent) for v in values), default=0)
    unit = Decimal(1).scaleb(min(0, places))
    return unit * max(1, isqrt(len(values)))


def _rule_text(r: Rule) -> str:
    if r.type == "sum":
        return f"sum of {r.of} = {r.equals}" + (f" (or {r.fallback})" if r.fallback else "")
    if r.type == "add":
        return " + ".join(r.terms) + "".join(f" - {m}" for m in r.minus) + f" = {r.equals}"
    return " × ".join(r.factors) + f" = {r.equals} (per item)"


def _show(x: Decimal) -> str:
    # grouped like the UI reads them: "735,000 ≠ 105,000", not "735000 != 105000" (2026-11-25, real receipt)
    return f"{x.normalize():,f}"


Numbers = dict[str, list[tuple[int, Decimal]]]


def _numbers(fields: list[Extracted], schema: Schema) -> Numbers:
    out: Numbers = defaultdict(list)
    for i, f in enumerate(fields):
        kind = schema.kind_of(f.field)
        if kind == "amount":
            v = amount(f.value)
        elif kind == "count":
            v = min(counts(f.value), default=None)
        else:
            continue
        if v is not None:
            out[f.field].append((i, v))
    return out


def check_rules(fields: list[Extracted], schema: Schema, decisions: list[Decision] | None = None) -> list[RuleResult]:
    """The schema's arithmetic on these values. With `decisions`, a failing rule sends its values to review."""
    values = _numbers(fields, schema)
    out: list[RuleResult] = []

    def fail(text: str, lhs: Decimal, rhs: Decimal, involved: list[int]) -> None:
        detail = f"{_show(lhs)} ≠ {_show(rhs)}"
        out.append(RuleResult(text, "fails", detail))
        for i in involved if decisions else ():
            decisions[i].flag(f"{text} does not hold ({detail})")  # type: ignore[index]

    def skip(text: str, *names: str | None) -> None:
        out.append(RuleResult(text, "skipped", "not read: " + ", ".join(n for n in names if n and not values.get(n))))

    def judge(
        text: str, parts: list[Decimal], lhs: Decimal, targets: list[tuple[int, Decimal]], used: list[int]
    ) -> None:
        """Every value read for the result must match: a second, different "total" is not covered by the first."""
        wrong = [(i, t) for i, t in targets if abs(lhs - t) > _tolerance([*parts, t])]
        if not wrong:
            out.append(RuleResult(text, "holds"))
        elif len(wrong) == len(targets):
            fail(text, lhs, wrong[0][1], used + [i for i, _ in targets])
        else:
            for i, t in wrong:
                fail(text, lhs, t, [i])

    for r in schema.rules:
        text = _rule_text(r)
        if r.type == "sum":
            items, targets, fallback = values.get(r.of or "", []), values.get(r.equals), values.get(r.fallback or "")
            if not items or not (targets or fallback):
                skip(text, r.of, r.equals, r.fallback)
                continue
            parts = [v for _, v in items]
            lhs = sum(parts, Decimal(0))
            if fallback and any(abs(lhs - t) <= _tolerance([*parts, t]) for _, t in fallback):
                # tax-inclusive line prices add up to the total, not to the pre-tax subtotal (CORD, Indonesia)
                out.append(RuleResult(text, "holds", "matches the fallback"))
            elif not targets:
                # without a subtotal, tax or service may sit between items and total: a match is evidence, a
                # mismatch is not (the false alarm this branch prevents was caught by a test, 2026-10-24)
                out.append(RuleResult(text, "skipped", "inconclusive against the fallback"))
            else:
                judge(text, parts, lhs, targets, [i for i, _ in items])
        elif r.type == "add":
            targets = values.get(r.equals)
            if not values.get(r.terms[0]) or not targets:
                skip(text, r.terms[0], r.equals)
                continue
            plus = [x for t in r.terms for x in values.get(t, [])]
            less = [x for m in r.minus for x in values.get(m, [])]
            parts = [v for _, v in plus + less]
            total = sum((v for _, v in plus), Decimal(0))
            # a discount is printed as "5.00" or as "-5.00"; both take 5.00 off
            readings = [
                total - sum((v for _, v in less), Decimal(0)),
                total - sum((abs(v) for _, v in less), Decimal(0)),
            ]
            lhs = min(readings, key=lambda x: abs(x - targets[0][1]))
            judge(text, parts, lhs, targets, [i for i, _ in plus + less])
        else:
            by_item: dict[int, dict[str, tuple[int, Decimal]]] = defaultdict(dict)
            for name in (*r.factors, r.equals):
                for i, v in values.get(name, []):
                    item = fields[i].item
                    if item is not None:
                        by_item[item].setdefault(name, (i, v))
            checked = False
            for found in by_item.values():
                if not all(n in found for n in (*r.factors, r.equals)):
                    continue
                checked = True
                target = found[r.equals]
                options = [_meanings(fields[found[n][0]].value, schema.kind_of(n)) for n in r.factors]
                results = [_multiply(c) for c in product(*options)]
                printed = [found[n][1] for n in r.factors if schema.kind_of(n) == "amount"]
                if any(abs(x - target[1]) <= _tolerance([*printed, target[1]]) for x in results):
                    out.append(RuleResult(text, "holds"))
                else:
                    lhs = _multiply(found[n][1] for n in r.factors)
                    fail(text, lhs, target[1], [found[n][0] for n in (*r.factors, r.equals)])
            if not checked:
                skip(text, *r.factors, r.equals)
    return out


def _meanings(value: str, kind: str) -> list[Decimal]:
    return sorted(counts(value)) if kind == "count" else [amount(value) or Decimal(0)]


def _multiply(xs: Iterable[Decimal]) -> Decimal:
    out = Decimal(1)
    for x in xs:
        out *= x
    return out


def verify(ex: Extraction, schema: Schema, *, min_confidence: float = MIN_CONFIDENCE) -> Verdict:
    fields = ex.fields
    decisions = [Decision() for _ in fields]

    if ex.second or not fields:
        agreed, missed = _pair_second(fields, ex.second, schema)
        for d, ok in zip(decisions, agreed, strict=True):
            if not ok:
                d.flag("the second read (image only) does not agree")
    else:
        missed = []
        for d in decisions:
            d.flag("no second read")

    for d, f in zip(decisions, fields, strict=True):
        if f.confidence is not None and f.confidence < min_confidence:
            d.flag(f"model confidence {f.confidence:.2f} is below {min_confidence:.2f}")
        if f.citation in CITATION_REASON:
            d.flag(CITATION_REASON[f.citation])
        spec = schema.field(f.field)
        if spec and spec.check and not CHECKS[spec.check](f.value):
            d.flag(f"{spec.check.upper()} check digit fails")

    # Only the same value in two roles counts: a currency symbol cited from "$33.10" next to that price is not one.
    cited_by: dict[tuple[int, str], set[int]] = defaultdict(set)
    for i, f in enumerate(fields):
        for w in f.evidence:
            cited_by[w, normalize(f.value) or f.value].add(i)
    for owners in cited_by.values():
        if len(owners) < 2:
            continue
        names = {fields[i].field for i in owners}
        for i in owners:
            if len(names) > 1:
                others = ", ".join(sorted(names - {fields[i].field}))
            else:  # one printed value given to two line items, or listed twice
                items = sorted({str(fields[j].item) for j in owners if j != i and fields[j].item is not None})
                others = fields[i].field + (f" of item {', '.join(items)}" if items else " a second time")
            decisions[i].flag(f"the same printed value is also cited as {others}")

    _check_items(fields, schema, decisions)
    rules = check_rules(fields, schema, decisions)
    return Verdict(decisions, rules, missed)


def _check_items(fields: list[Extracted], schema: Schema, decisions: list[Decision]) -> None:
    """The per-item arithmetic needs one value per field and item; anything else would drop out of it unnoticed."""
    once = {n for r in schema.rules if r.type == "product" for n in (*r.factors, r.equals)}
    seen: dict[tuple[str, int], list[int]] = defaultdict(list)
    for i, f in enumerate(fields):
        spec = schema.field(f.field)
        if spec is None or not spec.group:
            continue
        if f.item is None:
            decisions[i].flag("no line item number was given for this value")
        elif f.field in once:
            seen[f.field, f.item].append(i)
    for (_, item), same in seen.items():
        for i in same if len(same) > 1 else ():
            decisions[i].flag(f"line item {item} has {len(same)} values for this field")


def omitted(verdict: Verdict, fields: list[Extracted]) -> list[tuple[Extracted, Decision]]:
    """Values only the second read found, as values to review: read 1 may have skipped them, and a document that
    misses its total must not look finished. A value that merely disagrees with one of read 1 (same field, already in
    review) is that value's second opinion, not a missing one."""
    disputed = [
        f for f, d in zip(fields, verdict.decisions, strict=True) if any("does not agree" in x for x in d.reasons)
    ]
    out = []
    for m in sorted(verdict.possibly_missed, key=lambda m: not any(d.item == m.item for d in disputed)):
        rival = next((d for d in disputed if d.field == m.field and d.item == m.item), None) or next(
            (d for d in disputed if d.field == m.field), None
        )
        if rival is not None:
            disputed = [d for d in disputed if d is not rival]
            continue
        decision = Decision()
        decision.flag("only the second read (image only) found this value")
        out.append((m, decision))
    return out
