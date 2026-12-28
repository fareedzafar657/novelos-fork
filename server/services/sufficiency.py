"""Fail closed for canon answers while preserving candidate passages for inspection."""

from dataclasses import dataclass

from .release_review import norm


@dataclass(frozen=True)
class Claim:
    subject: str
    attribute: str
    aliases: tuple[str, ...]
    direct: bool

    def matches(self, query: str) -> bool:
        """Recognize single field lookups without dropping negation, dates or extra clauses."""
        question = norm(query).removesuffix("?").strip().replace("’", "'")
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
    return Claim(fact["subject"], fact["attribute"], tuple(selected["aliases"]) if selected else (), direct)


def clarify() -> dict:
    return {"decision": "clarify", "reason": "Clarify the subject or attribute before answering."}


def abstain(reason: str = "No eligible canon evidence. Leave the answer unknown.") -> dict:
    return {"decision": "abstain", "reason": reason}


def assess(query: str, claims: dict[str, Claim], packed: set[str]) -> dict:
    matches = [key for key, item in claims.items() if item.matches(query)]
    if len(matches) > 1:
        return clarify()
    if not matches:
        return abstain("No direct match. Ask for one subject and attribute, or check the sources.")
    key = matches[0]
    if not claims[key].direct:
        return abstain("This fact lacks uncontested direct canon support. Review the sources.")
    if key not in packed:
        return abstain("The required citation is missing from these results. Narrow the search.")
    return {"decision": "supported", "id": key, "reason": "Direct support for the indicated canon fact only."}
