"""Compile bounded field dependencies and preview a release without mutating the source."""

import math
import operator
from graphlib import CycleError, TopologicalSorter

from ..models.universe_schema import Attribute, Mapping, Proposal, Record, Structure

OPS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
Fields = dict[str, Attribute]


def _order(graph: dict[str, set[str]], label: str) -> list[str]:
    missing = set().union(*graph.values()).difference(graph)
    if missing:
        raise ValueError(f"Broken {label} reference: {', '.join(sorted(missing))}")
    try:
        return list(TopologicalSorter({k: sorted(v) for k, v in graph.items()}).static_order())
    except CycleError as exc:
        raise ValueError(f"Cyclic {label}: {' -> '.join(exc.args[1])}") from exc


def _check(field: Attribute, value) -> None:
    if field.kind == "number":
        if type(value) not in (float, int) or not math.isfinite(value):
            raise ValueError(f"{field.name} needs a finite number.")
        if field.minimum is not None and value < field.minimum:
            raise ValueError(f"{field.name} must be at least {field.minimum}.")
        if field.maximum is not None and value > field.maximum:
            raise ValueError(f"{field.name} cannot exceed {field.maximum}.")
    elif not isinstance(value, bool if field.kind == "boolean" else str):
        raise ValueError(f"Incompatible value for {field.name}.")


def compile_structure(structure: Structure) -> dict[str, Fields]:
    types = {t.key: t for t in structure.categories}
    if len(types) != len(structure.categories):
        raise ValueError("Category keys must be unique.")
    result: dict[str, Fields] = {}
    order = _order({k: {t.parent} if t.parent else set() for k, t in types.items()}, "inheritance")
    for key in order:
        category = types[key]
        fields = dict(result[category.parent]) if category.parent else {}
        for f in category.fields:
            if f.key in fields:
                raise ValueError(f"Duplicate or shadowed field in {category.name}: {f.key}")
            fields[f.key] = f
        if len(fields) > 128:
            raise ValueError("A category can use up to 128 fields including inherited fields.")
        graph: dict[str, set[str]] = {}
        for f in fields.values():
            graph[f.key] = set()
            if (f.kind == "reference") != bool(f.target) or (f.target and f.target not in types):
                raise ValueError(f"Broken relationship target for {f.name}.")
            if f.kind != "number" and (f.formula or f.minimum is not None or f.maximum is not None):
                raise ValueError(f"Only numeric fields support bounds and calculations: {f.name}.")
            if f.minimum is not None and f.maximum is not None and f.minimum > f.maximum:
                raise ValueError(f"Reversed limits for {f.name}.")
            if f.formula:
                for operand in (f.formula.left, f.formula.right):
                    if operand not in fields or fields[operand].kind != "number":
                        raise ValueError(f"Broken numeric reference in {f.name}: {operand}")
                    graph[f.key].add(operand)
            if f.when:
                dep = fields.get(f.when.field)
                if dep is None or dep.kind == "reference":
                    raise ValueError(f"Broken condition for {f.name}. Use a scalar field.")
                _check(dep, f.when.equals)
                graph[f.key].add(dep.key)
        result[key] = {k: fields[k] for k in _order(graph, "field dependency")}
    return result


def _evaluate(row: Record, fields: Fields, types: dict[str, str | None], by_id: dict[str, Record]) -> dict:
    active: dict = {}
    pending = []
    inactive = []
    for key, f in fields.items():
        if f.when and active.get(f.when.field) != f.when.equals:
            if f.when.field not in active:
                pending.append(key)
            else:
                inactive.append(key)
            continue
        value = row.values.get(key)
        if f.formula:
            a, b = active.get(f.formula.left), active.get(f.formula.right)
            if a is None or b is None:
                pending.append(key)
                continue
            if f.formula.op == "/" and b == 0:
                raise ValueError(f"{row.name}: division by zero in {f.name}.")
            value = OPS[f.formula.op](a, b)
        if value is None:
            if f.required:
                pending.append(key)
            continue
        _check(f, value)
        active[key] = value
    # Even inactive relationship values must resolve within this snapshot.
    for k, value in row.values.items():
        f = fields[k]
        _check(f, value)
        if f.target:
            target = by_id.get(str(value))
            kind: str | None = target.category if target else None
            while kind and kind != f.target:
                kind = types.get(kind)
            if kind is None:
                raise ValueError(f"{row.name}: broken reference or wrong category for {f.name}.")
    return {"key": row.key, "name": row.name, "active": active, "pending": pending, "inactive": inactive}


def preview(previous: Structure, records: list[Record], draft: Proposal) -> dict:
    before, after = compile_structure(previous), compile_structure(draft.structure)
    old_types = {t.key: t for t in previous.categories}
    new_types = {t.key: t for t in draft.structure.categories}
    changed = sorted(k for k in before.keys() | after.keys()
                     if before.get(k) != after.get(k) or old_types.get(k) != new_types.get(k))
    types = {t.key: t.parent for t in draft.structure.categories}
    old = {row.key: row for row in records}
    rows = {r.key: r.model_copy(deep=True) for r in draft.records}
    if len(rows) != len(draft.records) or old.keys() - rows.keys():
        raise ValueError("Keep every existing record and use unique record keys.")
    for candidate in rows.values():
        if candidate.category not in after:
            raise ValueError(f"Assign {candidate.name} to a valid category.")
    for mapping in draft.mappings:
        original, selected = old.get(mapping.record), rows.get(mapping.record)
        if not original or not selected or mapping.source not in original.values or mapping.target in selected.values:
            raise ValueError("A mapping requires an existing source and an empty destination.")
        dest = after[selected.category].get(mapping.target)
        if not dest or dest.formula or dest.kind != before[original.category][mapping.source].kind:
            raise ValueError("Incompatible mapping.")
        selected.values[dest.key] = original.values[mapping.source]
        if mapping.source in original.evidence:
            selected.evidence[dest.key] = original.evidence[mapping.source]
    removed: list[dict] = []
    suggestions: list[dict] = []
    affected, results = [], []
    truncated = False
    for row in rows.values():
        original = old.get(row.key)
        fields = after[row.category]
        prior = before[original.category] if original else {}
        for key in list(row.values):
            field = fields.get(key)
            if field is None or field.formula:
                if not original or original.values.get(key) != row.values[key]:
                    raise ValueError(f"Unknown or calculated input on {row.name}: {key}")
                row.values.pop(key)
                row.evidence.pop(key, None)
        if row.evidence.keys() - row.values.keys():
            raise ValueError(f"Evidence without a supplied value on {row.name}.")
        if not original or original != row or row.category in changed:
            affected.append(row.key)
        if original:
            removed.extend({"record": row.key, "field": key, "value": original.values[key]}
                           for key in sorted(original.values.keys() - row.values.keys()))
            for source, evidence in original.evidence.items():
                if source in row.values and row.values[source] != original.values[source] and row.evidence.get(source) == evidence:
                    raise ValueError(f"Review the evidence for the changed value of {source} on {row.name}.")
                if len(suggestions) >= 200:
                    truncated = True
                    continue
                for dest in fields.values():
                    if len(suggestions) >= 200:
                        truncated = True
                        break
                    if dest.key in row.values or dest.formula or dest.kind != prior[source].kind:
                        continue
                    if dest.name.casefold() != prior[source].name.casefold() and not (
                        dest.description and dest.description == prior[source].description
                    ):
                        continue
                    choice = Mapping(record=row.key, source=source, target=dest.key)
                    suggestions.append({"mapping": choice.model_dump(), "evidence": evidence,
                                        "value": original.values[source]})
        results.append(_evaluate(row, fields, types, rows))
    dependencies = {k: [f.model_dump() for f in fields.values() if f.formula or f.when or f.target]
                    for k, fields in after.items()}
    return {"records": [row.model_dump() for row in rows.values()], "results": results, "affected": affected,
            "removed": removed, "suggestions": suggestions, "dependencies": dependencies,
            "changed_categories": changed, "truncated": truncated}
