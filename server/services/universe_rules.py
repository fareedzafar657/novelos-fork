"""Data-only universe predicates. Preview and pinned review run this same interpreter."""

import operator
from collections.abc import Sequence
from itertools import combinations
from typing import Literal

from pydantic import Field
from sqlmodel import Session

from ..models import UniverseRuleSet
from ..models.universe_schema import Key, Name, Record, Strict, Structure, Text, Value
from . import schema_changes

COMPARE = {"eq": operator.eq, "ne": operator.ne, "lt": operator.lt,
           "le": operator.le, "gt": operator.gt, "ge": operator.ge}
INVERSE = {"eq": "ne", "ne": "eq", "lt": "ge", "le": "gt", "gt": "le", "ge": "lt"}


class Test(Strict):
    field: Key
    op: Literal["eq", "ne", "lt", "le", "gt", "ge"]
    value: Value


class ExceptionCase(Test):
    reason: Text


class Rule(Strict):
    key: Key
    title: Name
    description: str = Field(default="", max_length=1000)
    category: Key
    kind: Literal["strict", "tendency", "speculation"]
    severity: Literal["error", "warning", "info"]
    when: list[Test] = Field(default_factory=list, max_length=8)
    action: Literal["require", "forbid"]
    alternatives: list[Test] = Field(min_length=1, max_length=8)
    exceptions: list[ExceptionCase] = Field(default_factory=list, max_length=8)


class RuleBook(Strict):
    rules: list[Rule] = Field(max_length=64)


def stored(s: Session, key: str) -> list[Rule]:
    row = s.get(UniverseRuleSet, key)
    return RuleBook.model_validate({"rules": row.rules}).rules if row else []


def _in_scope(category: str | None, scope: str, parents: dict) -> bool:
    while category:
        if category == scope:
            return True
        category = parents.get(category)
    return False


def validate(shape: Structure, records: list[Record], rules: list[Rule]) -> None:
    if len({r.key for r in rules}) != len(rules):
        raise ValueError("Use a distinct identifier for every rule.")
    fields = schema_changes.compile_structure(shape)
    parents = {c.key: c.parent for c in shape.categories}
    categories = {r.key: r.category for r in records}
    for rule in rules:
        if rule.category not in fields:
            raise ValueError(f"{rule.title} needs a valid category.")
        for test in [*rule.when, *rule.alternatives, *rule.exceptions]:
            field = fields[rule.category].get(test.field)
            if not field:
                raise ValueError(f"{rule.title} refers to a missing field. Revise the rule first.")
            if field.kind != "number" and test.op not in ("eq", "ne"):
                raise ValueError(f"Ordering requires a number in {rule.title}.")
            schema_changes._check(field, test.value)
            if field.target and not _in_scope(categories.get(str(test.value), ""), field.target, parents):
                raise ValueError(f"Broken relationship in {rule.title}.")


def _predicate(test: Test, values: dict) -> bool | None:
    return COMPARE[test.op](values[test.field], test.value) if test.field in values else None


def _decision(rule: Rule, values: dict) -> tuple[str, str, list[str]]:
    conditions = [_predicate(t, values) for t in rule.when]
    if False in conditions:
        return "outside", "Trigger not met.", []
    if None in conditions:
        return "unresolved", "Unknown trigger.", [t.field for t in rule.when if t.field not in values]
    for case in rule.exceptions:
        if _predicate(case, values):
            return "exception", case.reason, []
    unknown = [case.field for case in rule.exceptions if case.field not in values]
    if unknown:
        return "unresolved", "An exception may apply.", unknown
    outcomes = [_predicate(t, values) for t in rule.alternatives]
    if True not in outcomes and None in outcomes:
        return "unresolved", "Missing input.", [t.field for t in rule.alternatives if t.field not in values]
    if (True in outcomes) == (rule.action == "require"):
        return "pass", "Requirement met." if rule.action == "require" else "No prohibited match.", []
    status = {"strict": "violation", "tendency": "deviation", "speculation": "hypothesis"}[rule.kind]
    return status, "No prerequisite matched." if rule.action == "require" else "Prohibited condition matched.", []


def _signature(tests: Sequence[Test]) -> frozenset:
    return frozenset((t.field, t.op, t.value) for t in tests)


def _incompatible(a: Rule, b: Rule) -> bool:
    # One requires an option while the other forbids every such option.
    if a.action != b.action:
        positive, negative = (a, b) if a.action == "require" else (b, a)
        if _signature(positive.alternatives) <= _signature(negative.alternatives):
            return True
    if len(a.alternatives) != 1 or len(b.alternatives) != 1:
        return False
    x, y = a.alternatives[0], b.alternatives[0]
    if x.field != y.field:
        return False
    p = x.op if a.action == "require" else INVERSE[x.op]
    q = y.op if b.action == "require" else INVERSE[y.op]
    if p == "eq":
        return not COMPARE[q](x.value, y.value)
    if q == "eq":
        return not COMPARE[p](y.value, x.value)
    if p in ("lt", "le") and q in ("gt", "ge"):
        p, q, x, y = q, p, y, x
    return p in ("gt", "ge") and q in ("lt", "le") and (
        float(x.value) > float(y.value) or (x.value == y.value and (p == "gt" or q == "lt")))


def evaluate(shape: Structure, records: list[Record], rules: list[Rule], scenario: Record | None = None) -> dict:
    validate(shape, records, rules)
    parents = {c.key: c.parent for c in shape.categories}
    fields = schema_changes.compile_structure(shape)
    by_id = {row.key: row for row in records}
    if scenario:
        if scenario.category not in fields or scenario.key in by_id:
            raise ValueError("Choose a valid category and a separate scenario identifier.")
        for key in scenario.values:
            if key not in fields[scenario.category] or fields[scenario.category][key].formula:
                raise ValueError("Use only editable scenario fields.")
    decisions = []
    applicable: dict[str, set[str]] = {r.key: set() for r in rules}
    for row in [*records, *([scenario] if scenario else [])]:
        values = schema_changes._evaluate(row, fields[row.category], parents, by_id)["active"]
        for rule in rules:
            if not _in_scope(row.category, rule.category, parents):
                continue
            status, reason, unknown = _decision(rule, values)
            if status not in ("outside", "unresolved", "exception"):
                applicable[rule.key].add(row.key)
            severity = "info"
            if status == "violation":
                severity = rule.severity
            elif status == "deviation" and rule.severity != "info":
                severity = "warning"
            decisions.append({"rule": rule.key, "record": row.key, "name": row.name, "status": status,
                              "severity": severity, "reason": reason,
                              "missing": [fields[row.category][k].name for k in dict.fromkeys(unknown)]})
    conflicts = []
    for a, b in combinations(rules, 2):
        if not (_in_scope(a.category, b.category, parents) or _in_scope(b.category, a.category, parents)):
            continue
        same_scope = (_signature(a.when) == _signature(b.when)
                      and _signature(a.exceptions) == _signature(b.exceptions))
        if not same_scope and applicable[a.key].isdisjoint(applicable[b.key]):
            continue
        if _incompatible(a, b):
            conflicts.append({"left": a.key, "right": b.key, "blocking": a.kind == b.kind == "strict"})
    return {"decisions": decisions, "conflicts": conflicts}
