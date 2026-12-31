"""Comparing printed values: what counts as the same string, number or amount."""

from __future__ import annotations

import re
import unicodedata


def normalize(s: str) -> str:
    """Letters and digits of any script, lower case, without diacritics: OCR drops those more often than letters."""
    text = unicodedata.normalize("NFKD", str(s).casefold()).replace("ı", "i")
    return "".join(ch for ch in text if ch.isalnum())


def exact_key(s: str) -> str:
    """Stricter than `normalize`: diacritics count ("ŞOK" is not "ÇOK") and so does a separator between two digits
    ("1.5 L" is not "15 L"), whichever of . and , was printed."""
    text = unicodedata.normalize("NFC", str(s).casefold()).replace("ı", "i").replace("i̇", "i")
    text = re.sub(r"(?<=\d)[.,](?=\d)", "\0", text)
    return "".join(ch for ch in text if ch.isalnum() or ch == "\0")


def digit_groups(s: str) -> list[str]:
    """The numbers of a date in printed order, without leading zeros: "01/11/2024" is not "11/1/2024"."""
    return [g.lstrip("0") for g in re.findall(r"\d+", str(s))]


def digits(s: str) -> int | None:
    d = "".join(ch for ch in str(s) if ch.isdecimal())
    return int(d) if d else None


def quantity(s: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", str(s))
    return float(m.group(0).replace(",", ".")) if m else None
