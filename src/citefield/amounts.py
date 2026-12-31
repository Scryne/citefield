"""Printed amounts and check digits.

Amounts are parsed without a locale: the last separator is a decimal point when one or two digits follow it.
"23.000" (Indonesian thousands), "1,234.50" and "1.234,50" all parse; "1,5" is 1.5. Three digits after it are a
thousands group unless the printing says otherwise ("0.125", "1234.567", "1,234.567").
"""

from __future__ import annotations

import re
from decimal import Decimal

# digits with separators; a space (or an apostrophe) only joins a group of exactly three digits ("1 234,50")
_NUMBER = re.compile(r"(?:(?<!\w)[.,])?\d+(?:[.,]\d+|[ '’]\d{3}(?!\d))*")
MINUS = "-−–"
_CURRENCY = r"(?:[^\w\s()%.,]|[^\W\d_]{1,4}\.?)?\s*"  # "$", "€", "Rp", "USD"; optional
_SIGN_BEFORE = re.compile(rf"(?:^|[^\w)])[{MINUS}]\s*{_CURRENCY}$")
_SIGN_AFTER = re.compile(rf"^[{MINUS}](?!\s*\d)")
_OPEN = re.compile(rf"\(\s*{_CURRENCY}$")
_CLOSE = re.compile(rf"^\s*{_CURRENCY}\)")


def _split(raw: str) -> tuple[str, str]:
    """Whole and decimal part of one printed number."""
    seps = [i for i, ch in enumerate(raw) if ch in ".,"]
    if not seps:
        return raw, ""
    whole, frac = raw[: seps[-1]], raw[seps[-1] + 1 :]
    earlier = {raw[i] for i in seps[:-1]}
    if len(frac) == 3:
        grouped = len(re.sub(r"^\D+", "", re.split(r"[.,]", whole)[-1])) <= 3 and whole.strip("0") != ""
        other_kind = bool(earlier) and raw[seps[-1]] not in earlier
        if grouped and not other_kind:
            return raw, ""
    elif len(frac) > 3 and raw[seps[-1]] in earlier:
        return raw, ""  # not a number format we know; keep every digit
    return whole, frac


def one_number(text: str) -> bool:
    """Whether all digits of the text belong to a single printed number: "1 234,50" does, "45 00" does not."""
    m = _NUMBER.search(text)
    return m is not None and not any(ch.isdecimal() for ch in text[m.end() :])


def amount(text: str) -> Decimal | None:
    text = re.sub(r"[\u00a0\u2009\u202f]", " ", text)
    m = _NUMBER.search(text)
    if not m:
        return None
    before, after = text[: m.start()], text[m.end() :]
    negative = bool(
        _SIGN_BEFORE.search(before) or _SIGN_AFTER.search(after) or (_OPEN.search(before) and _CLOSE.search(after))
    )
    whole, frac = _split(m.group(0))
    # the exponent keeps the printed precision: 23000 for "23.000", 12.50 for "12.50"
    value = Decimal(f"{re.sub(r'[^0-9]', '', _ascii(whole)) or '0'}" + (f".{_ascii(frac)}" if frac else ""))
    return -value if negative else value


def _ascii(number: str) -> str:
    return "".join(str(int(ch)) if ch.isdecimal() else ch for ch in number)


def counts(text: str) -> set[Decimal]:
    """What a printed quantity can mean. "1,000" is a thousand pieces or one kilogram; "2x" is 2."""
    m = re.search(r"\d+(?:[.,]\d+)*", text)
    if not m:
        return set()
    raw = _ascii(m.group(0))
    out = {Decimal(raw.replace(",", "."))} if len(re.findall(r"[.,]", raw)) <= 1 else set()
    if re.fullmatch(r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*", raw):
        out.add(Decimal(re.sub(r"\D", "", raw)))
    value = out or {amount(raw) or Decimal(0)}
    return {-v for v in value} if _SIGN_BEFORE.search(text[: m.start()]) else value


def iban_ok(text: str) -> bool:
    s = re.sub(r"\s", "", text).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    moved = s[4:] + s[:4]
    return int("".join(str(int(ch, 36)) for ch in moved)) % 97 == 1


def tckn_ok(text: str) -> bool:
    """Turkish national id: 11 digits, first non-zero, two check digits."""
    d = [int(c) for c in re.sub(r"\D", "", text)]
    if len(d) != 11 or d[0] == 0:
        return False
    if ((sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10) != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]


def vkn_ok(text: str) -> bool:
    """Turkish tax number: 10 digits, last one a check digit."""
    d = [int(c) for c in re.sub(r"\D", "", text)]
    if len(d) != 10:
        return False
    total = 0
    for i in range(9):
        t = (d[i] + 9 - i) % 10
        v = (t * 2 ** (9 - i)) % 9
        if t != 0 and v == 0:
            v = 9
        total += v
    return (10 - total % 10) % 10 == d[9]


def luhn_ok(text: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", text)]
    if len(d) < 2:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2:
            n *= 2
            n -= 9 if n > 9 else 0
        total += n
    return total % 10 == 0


CHECKS = {"iban": iban_ok, "tckn": tckn_ok, "vkn": vkn_ok, "luhn": luhn_ok}
