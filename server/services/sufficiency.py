"""Resolve explicit field paths only within a caller's already authorized canon projection."""

from collections import defaultdict
from dataclasses import dataclass

from .release_review import norm

# Each rule must consume the whole question. The captured name still has
# to match a known subject or alias, including any dates or negation in it.
_QUESTIONS = (
    ("who owns ", "", "owner"),
    ("to whom does ", " belong", "owner"),
    ("who does ", " belong to", "owner"),
    ("who pilots ", "", "pilot"),
    ("who flies ", "", "pilot"),
    ("which pilot flies ", "", "pilot"),
    ("what banner does ", " use", "banner"),
    ("which banner does ", " use", "banner"),
    ("where is ", " located", "location"),
    ("which province contains ", "", "province"),
    ("who trained ", "", "trained by"),
    ("who steers ", "", "pilot"),
    ("who leads ", "", "leader"),
    ("who is in command of ", "", "leader"),
    ("who built ", "", "builder"),
    ("who founded ", "", "founder"),
    ("where was ", " born", "birthplace"),
    ("which town is ", " a native of", "birthplace"),
    ("what color is ", "", "color"),
    ("what colour is ", "", "color"),
    ("how many people live in ", "", "population"),
    ("how many inhabitants does ", " have", "population"),
    ("how much does entry to ", " cost", "fee"),
    ("how much does it cost to enter ", "", "fee"),
    ("how high is ", "", "height"),
    ("how tall is ", "", "height"),
    ("how deep is ", "", "depth"),
    ("what is ", " made of", "material"),
    ("what is ", " made from", "material"),
    ("when does ", " open", "opening"),
)


def lookup(query: str) -> str:
    """Translate complete, positive question forms to explicit field lookups."""
    question = norm(query).removesuffix("?").removesuffix(".").strip().replace("’", "'")
    if question.startswith(("what's ", "who's ")):
        question = question.replace("'s ", " is ", 1)
    if question.startswith("describe the ") and " of " in question:
        return question.removeprefix("describe the ")
    for prefix, suffix, field in _QUESTIONS:
        if question.startswith(prefix) and question.endswith(suffix):
            name = question.removeprefix(prefix).removesuffix(suffix)
            if name:
                return f"{field} of {name}"
    return question


# Additional question labels for a stored field. Direction matters: a question
# about training can have competing trainer and mentor records. Never rewrite
# names or values, or treat a birthplace as evidence of a home town.
_LABELS = {
    "standard": ("banner",),
    "location": ("site",),
    "site": ("location",),
    "mentor": ("trained by",),
    "trainer": ("trained by",),
    "hometown": ("home town",),
    "home town": ("hometown",),
}


def _labels(attribute: str) -> tuple[str, ...]:
    field = norm(attribute)
    return (field, *_LABELS.get(field, ()))


def search_terms(query: str) -> str:
    """Include alternative downstream field names before SQL candidate selection."""
    question = lookup(query)
    fields = _fields(question)[1:]
    alternatives = [key for key, labels in _LABELS.items() if any(f in labels for f in fields)]
    return " ".join([question, *alternatives])


@dataclass(frozen=True)
class Claim:
    subject: str
    attribute: str
    aliases: tuple[str, ...]
    direct: bool
    value: str = ""

    def matches(self, query: str) -> bool:
        """Recognize single field lookups without dropping negation, dates or extra clauses."""
        return self.matches_lookup(lookup(query))

    def matches_lookup(self, question: str) -> bool:
        return any(self._matches_field(question, field) for field in _labels(self.attribute))

    def _matches_field(self, question: str, field: str) -> bool:
        for label in (self.subject, *self.aliases):
            name = norm(label).replace("’", "'")
            if not name or not field:
                continue
            forms = {f"{name} {field}", f"{name}'s {field}", f"{field} of {name}", f"the {field} of {name}"}
            # Keep literal names such as "The Crossing" in the candidate
            # set too. Multiple matching records still require clarification.
            forms.update((f"{field} of the {name}", f"the {field} of the {name}"))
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


REVERSE_STUDENT = "who studied under a student of "


def multi_hop(query: str) -> bool:
    question = lookup(query)
    return question.startswith(REVERSE_STUDENT) or 3 <= len(_fields(question)) <= 4


def trace_path(query: str, claims: dict[str, Claim]) -> Path | None:
    """Two or three explicit hops. Never infer a relation from co-occurrence."""
    if not claims:
        return None
    question = lookup(query)
    incoming = question.startswith(REVERSE_STUDENT)
    if incoming:
        start, fields = question[len(REVERSE_STUDENT):], ["student_of", "student_of"]
    else:
        start, *fields = _fields(question)
        if len(fields) < 2:
            return None
        if "の" not in question and question.count(" of ") >= 2 and "'s " not in question:
            # "site of Hall of Frost" may refer to a literal Hall of Frost.
            # Preserve articles inside names and reject competing path roots.
            labels = {norm(name) for item in claims.values()
                      for name in (item.subject, *item.aliases)}
            parts = question.split(" of ")
            roots = []
            for i in range(1, len(parts)):
                name = " of ".join(parts[i:])
                if name in labels or name.removeprefix("the ") in labels:
                    roots.append((i, name))
            if len(roots) > 1:
                return Path(ambiguous=True)
            if roots:
                depth, start = roots[0]
                fields = fields[-depth:]
                if depth == 1:
                    return None
        elif "の" in question and start and all(fields):
            # A registered name can itself contain の.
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
        for field in _labels(item.attribute):
            if field in fields:
                edges[field].append(key)
        subject = norm(item.subject)
        names[subject].add(subject)
        if item.direct:
            for alias in item.aliases:
                names[norm(alias)].add(subject)

    # Resolve an optional article only on the question's root, never on
    # stored values. A literal "The ..." can name a different entity.
    if not incoming and start.startswith("the ") and start[4:] in names:
        if start in names and names[start] != names[start[4:]]:
            return Path(ambiguous=True)
        if start not in names:
            start = start[4:]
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


@dataclass(frozen=True)
class Selection:
    path: Path | None
    matches: tuple[str, ...] = ()

    def priority(self, claims: dict[str, Claim]) -> tuple[str, ...]:
        if self.path is not None:
            return self.path.keys
        if len(self.matches) == 1 and claims[self.matches[0]].direct:
            return self.matches
        return ()


def select_evidence(query: str, claims: dict[str, Claim]) -> Selection:
    """Resolve against the full authorized set before card or hit limits hide alternatives."""
    path = trace_path(query, claims)
    if path is not None:
        return Selection(path)
    question = lookup(query)
    return Selection(None, tuple(key for key, item in claims.items() if item.matches_lookup(question)))


def clarify() -> dict:
    return {"decision": "clarify", "reason": "Clarify the subject or attribute before answering."}


def abstain(reason: str = "No eligible canon evidence. Leave the answer unknown.") -> dict:
    return {"decision": "abstain", "reason": reason}


def assess(query: str, claims: dict[str, Claim], packed: set[str], *, selection: Selection | None = None) -> dict:
    selection = selection or select_evidence(query, claims)
    path = selection.path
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
    matches = selection.matches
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
