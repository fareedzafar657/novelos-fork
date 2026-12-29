"""Resolve explicit field paths only within a caller's already authorized canon projection."""

from collections import defaultdict
from dataclasses import dataclass

from .release_review import norm


def lookup(query: str) -> str:
    """Translate complete, positive question forms to explicit field lookups."""
    question = norm(query).removesuffix("?").strip().replace("’", "'")
    for verb, field in (("owns", "owner"), ("pilots", "pilot"), ("leads", "leader")):
        prefix = f"who {verb} "
        if question.startswith(prefix):
            return f"{field} of " + question[len(prefix):]
    if question.startswith("where was ") and question.endswith(" born"):
        return "birthplace of " + question[10:-5]
    return question


@dataclass(frozen=True)
class Claim:
    subject: str
    attribute: str
    aliases: tuple[str, ...]
    direct: bool
    value: str = ""

    def matches(self, query: str) -> bool:
        """Recognize single field lookups without dropping negation, dates or extra clauses."""
        question = lookup(query)
        field = norm(self.attribute)
        for label in (self.subject, *self.aliases):
            name = norm(label).replace("’", "'")
            if not name or not field:
                continue
            forms = {f"{name} {field}", f"{name}'s {field}", f"{field} of {name}", f"the {field} of {name}"}
            if question in forms or question in {f"{name}の{field}", f"{name}の{field}は"}:
                return True
            for prefix in ("what is ", "who is "):
                if question.startswith(prefix) and question[len(prefix):] in forms:
                    return True
        return False


def claim(fact: dict, selected: dict | None) -> Claim:
    direct = bool(selected and selected["direct"] and fact["status"] == "verified"
                  and not fact["conflict"] and not fact["override"] and selected["position"]
                  and not selected.get("unseen") and not selected.get("copied_from")
                  and not any(a["replaces"] == selected["id"] for a in fact["accounts"]))
    return Claim(fact["subject"], fact["attribute"], tuple(selected["aliases"]) if selected else (), direct,
                 selected.get("value", "") if direct else "")


@dataclass(frozen=True)
class Path:
    keys: tuple[str, ...] = ()
    answer: str = ""
    ambiguous: bool = False
    truncated: bool = False


def _fields(question: str) -> list[str]:
    """Return the starting name followed by the fields in traversal order."""
    for prefix in ("who is ", "what is "):
        if question.startswith(prefix):
            question = question[len(prefix):]
            break
    if "の" in question:
        return question.removesuffix("は").split("の")
    *outer, inner = question.split(" of ")
    return [*inner.split("'s "), *(field.removeprefix("the ") for field in reversed(outer))]


def trace_path(query: str, claims: dict[str, Claim]) -> Path | None:
    """Two or three explicit hops. Never infer a relation from co-occurrence."""
    if not claims:
        return None
    question = lookup(query)
    reverse = "who studied under a student of "
    incoming = question.startswith(reverse)
    if incoming:
        start, fields = question[len(reverse):], ["student_of", "student_of"]
    else:
        start, *fields = _fields(question)
        if len(fields) < 2:
            return None
        if "の" in question and start and all(fields):
            # A registered name can itself contain の. Never choose between
            # a literal name and a shorter, independently known path root.
            labels = {norm(name) for item in claims.values()
                      for name in (item.subject, *item.aliases)}
            parts = [start, *fields]
            roots = [i for i in range(1, len(parts)) if "の".join(parts[:i]) in labels]
            if len(roots) > 1:
                return Path(ambiguous=True)
            if roots and roots[0] > 1:
                start = "の".join(parts[:roots[0]])
                fields = parts[roots[0]:]
                if len(fields) == 1:
                    return None
    if len(fields) > 3:
        return Path(truncated=True)
    if not start or not all(fields):
        return Path()

    # Resolve aliases before filtering by the requested attribute. A missing
    # field on one namesake cannot disambiguate the other namesake.
    names: dict[str, set[str]] = defaultdict(set)
    edges: dict[str, list[str]] = defaultdict(list)
    for key, item in claims.items():
        field = norm(item.attribute)
        if field in fields:
            edges[field].append(key)
        subject = norm(item.subject)
        names[subject].add(subject)
        if item.direct:
            for alias in item.aliases:
                names[norm(alias)].add(subject)

    current = start
    visited: set[str] = set()
    keys = []
    for field in fields:
        identities = names.get(current, {current})
        if len(identities) != 1:
            return Path(ambiguous=True)
        entity = next(iter(identities))
        if entity in visited:
            return Path()
        visited.add(entity)
        matches = []
        for key in edges[field]:
            item = claims[key]
            if incoming:
                target = norm(item.value)
                targets = names.get(target, {target})
                if entity not in targets:
                    continue
                if len(targets) != 1:
                    return Path(ambiguous=True)
                # A reverse edge only cites the learner's record. Do not
                # borrow an alias from a separate, uncited teacher record.
                if target != current:
                    return Path()
            elif norm(item.subject) != entity:
                continue
            matches.append(key)
            if len(matches) > 50:
                return Path(truncated=True)
        if len(matches) != 1:
            return Path(ambiguous=bool(matches))
        key = matches[0]
        edge = claims[key]
        if not edge.direct or not edge.value.strip():
            return Path()
        if not incoming and current != entity and current not in {norm(a) for a in edge.aliases}:
            return Path()
        keys.append(key)
        answer = edge.subject if incoming else edge.value
        current = norm(answer)
        if visited.intersection(names.get(current, {current})):
            return Path()
    return Path(tuple(keys), answer)


def clarify() -> dict:
    return {"decision": "clarify", "reason": "Clarify the subject or attribute before answering."}


def abstain(reason: str = "No eligible canon evidence. Leave the answer unknown.") -> dict:
    return {"decision": "abstain", "reason": reason}


def assess(query: str, claims: dict[str, Claim], packed: set[str], *, path: Path | None = None) -> dict:
    if path is None:
        path = trace_path(query, claims)
    if path is not None:
        if path.truncated:
            return abstain("Traversal limit reached. Ask a narrower question.")
        if path.ambiguous:
            return clarify()
        if not path.keys:
            return abstain("A link is missing, circular or lacks uncontested direct support.")
        if not packed.issuperset(path.keys):
            return abstain("The results omit a required citation. Increase the evidence budget.")
        return {"decision": "supported", "id": path.keys[-1], "path": list(path.keys), "answer": path.answer,
                "reason": "Each step has a direct citation. Only the requested field is supported."}
    matches = [key for key, item in claims.items() if item.matches(query)]
    if len(matches) > 1:
        return clarify()
    if not matches:
        return abstain("No direct match. Check the subject, field names and sources.")
    key = matches[0]
    if not claims[key].direct:
        return abstain("This fact lacks uncontested direct canon support. Review the sources.")
    if key not in packed:
        return abstain("The required citation is missing from these results. Narrow the search.")
    return {"decision": "supported", "id": key, "reason": "Direct support for the indicated canon fact only."}
