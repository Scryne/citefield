"""Extraction schemas: typed, described fields (K-Şema, S3). JSON on disk so users can write their own."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Literal, cast

Kind = Literal["text", "amount", "count", "date", "id"]
KINDS: tuple[str, ...] = ("text", "amount", "count", "date", "id")
CHECKS: tuple[str, ...] = ("iban", "tckn", "vkn", "luhn")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: Kind
    description: str = ""
    group: str | None = None  # repeated group such as line items; members carry an item number
    anchor: bool = False  # the group field that starts an item (its name); K-Satır measures rows from it
    check: str | None = None  # check digit: iban, tckn, vkn, luhn


@dataclass(frozen=True)
class Rule:
    """Arithmetic that must hold between printed values.

    - sum: the values of `of` (a group field, all items) add up to `equals`; if `equals` is absent, to `fallback`.
    - add: sum(terms) - sum(minus) == equals; a field printed several times (tax lines) counts with all its values.
    - product: per item, the product of `factors` == `equals`.
    A rule is skipped, not failed, when `equals` or the first of `of`/`terms`/`factors` was not extracted; other
    terms that are absent count as zero (a receipt without a service charge prints none).
    """

    type: Literal["sum", "add", "product"]
    equals: str
    of: str | None = None
    fallback: str | None = None
    terms: tuple[str, ...] = ()
    minus: tuple[str, ...] = ()
    factors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Schema:
    name: str
    description: str
    fields: tuple[FieldSpec, ...]
    rules: tuple[Rule, ...] = ()

    def field(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    def kind_of(self, name: str) -> Kind:
        f = self.field(name)
        return f.kind if f else "text"


def _names(r: dict[str, Any], key: str) -> tuple[str, ...]:
    value = r.get(key) or ()
    if isinstance(value, str) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"rule: {key!r} must be a list of field names")
    return tuple(value)


def _check_rule(rule: Rule, kinds: dict[str, str], groups: dict[str, str | None]) -> None:
    """A rule that can never run, or would crash, is refused when the schema is saved, not met by a document later."""
    need = {"sum": ("of",), "add": ("terms",), "product": ("factors",)}[rule.type]
    for key in need:
        if not getattr(rule, key):
            raise ValueError(f"a {rule.type} rule needs {key!r}")
    used = [n for n in (rule.equals, rule.of, rule.fallback, *rule.terms, *rule.minus, *rule.factors) if n]
    if unknown := [n for n in used if n not in kinds]:
        raise ValueError(f"rule refers to unknown fields {unknown}")
    if wrong := [n for n in used if kinds[n] not in ("amount", "count")]:
        raise ValueError(f"rules work on amounts and counts; {wrong} are not")
    if rule.type == "product":
        if len({groups[n] for n in used}) != 1 or groups[rule.equals] is None:
            raise ValueError("a product rule needs fields of one line item group")
    elif groups[rule.equals] is not None:
        raise ValueError(f"{rule.equals!r} repeats per line item and cannot be the result of a {rule.type} rule")


def parse(data: dict[str, Any]) -> Schema:
    if not isinstance(data, dict):
        raise ValueError("a schema is a JSON object with a 'fields' list")
    raw_fields = data.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        raise ValueError("schema needs a non-empty 'fields' list")
    fields = []
    for f in raw_fields:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not f["name"].strip():
            raise ValueError("every field needs a name")
        if len(f["name"]) > 100 or f["name"] != f["name"].strip():
            raise ValueError(f"field {f['name'][:40]!r}: names have at most 100 characters and no spaces around them")
        for key in ("description", "group"):
            if f.get(key) is not None and not isinstance(f[key], str):
                raise ValueError(f"field {f['name']!r}: {key} must be text")
        kind = f.get("kind", "text")
        if kind not in KINDS:
            raise ValueError(f"field {f.get('name')!r}: kind must be one of {', '.join(KINDS)}")
        check = f.get("check")
        if check is not None and check not in CHECKS:
            raise ValueError(f"field {f.get('name')!r}: check must be one of {', '.join(CHECKS)}")
        fields.append(
            FieldSpec(
                f["name"],
                cast(Kind, kind),
                f.get("description") or "",
                f.get("group") or None,
                bool(f.get("anchor")),
                check,
            )
        )
    names = [f.name for f in fields]
    if len(set(names)) != len(names):
        raise ValueError("field names must be unique")
    for g in {f.group for f in fields if f.group}:
        if sum(f.anchor for f in fields if f.group == g) != 1:
            raise ValueError(f"group {g!r} needs exactly one anchor field")
    rules = []
    for r in data.get("rules") or []:
        if not isinstance(r, dict) or r.get("type") not in ("sum", "add", "product"):
            raise ValueError(f"rule type must be sum, add or product: {r}")
        for key in ("equals", "of", "fallback"):
            if (key == "equals" or r.get(key)) and not isinstance(r.get(key), str):
                raise ValueError(f"rule: {key!r} must be a field name")
        rule = Rule(
            r["type"],
            r["equals"],
            r.get("of") or None,
            r.get("fallback") or None,
            _names(r, "terms"),
            _names(r, "minus"),
            _names(r, "factors"),
        )
        _check_rule(rule, {f.name: f.kind for f in fields}, {f.name: f.group for f in fields})
        rules.append(rule)
    return Schema(str(data.get("name", "custom")), str(data.get("description", "")), tuple(fields), tuple(rules))


def load(name_or_path: str) -> Schema:
    """A bundled template by name (`invoice`, `receipt`, and the evaluation schemas) or a JSON file path."""
    p = Path(name_or_path)
    if p.suffix == ".json" and p.exists():
        return parse(json.loads(p.read_text("utf-8")))
    template = resources.files("citefield.schema").joinpath(f"templates/{name_or_path}.json")
    if not template.is_file():
        raise FileNotFoundError(f"unknown schema {name_or_path!r}")
    return parse(json.loads(template.read_text("utf-8")))
