"""What a `route.file` routes on — read one way by the router, the validation
and the fingerprints (2026-10-28).

A file router is a switch over what KIND a file is, and nothing else: its
rules name ONE fact of the file (`FIELDS`), each with a value, and each value
goes to exactly one outcome. So the rules are a table, not a list: no rule
comes before another, a file matches at most one, and what matches none is
`other`.

That is what lets the steps below a router be keyed by their own outcome
(`port_key`) instead of by the router's whole rule set. Until today a step's
key included the router's key, which held every rule, so teaching the router
`.ppt` re-keyed the PDF branch and every other branch that gained nothing.
Keyed per outcome, a branch moves only when the values routed down IT move.
For that to be true, which files an outcome receives must depend on its own
values alone — which is exactly what an ordered list of rules with a free
choice of fact and operator cannot promise, and an exclusive table can. The
`other` outcome receives what no value names, so its key is every value.

The router's OWN key still holds every rule (`canonical`, in no order): when
the table changes, every file is routed again, which is cheap and
deterministic.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

#: The facts a file router may route on. Each has one value per file, so a
#: table over one of them sends a file down one outcome. `plugin` is who
#: claims the kind, `content_type` the recorded media type, `extension` the
#: name's last suffix — the one a person sees.
FIELDS = ("plugin", "content_type", "extension")

#: What leaves the router for a file no value names.
OTHER = "other"


def normal(field: str, value) -> str:
    """A value as the router compares it: media types and extensions without
    regard to case (`macroEnabled` is spelled with a capital in a manifest and
    without one where the host derived it from a name), an extension with its
    dot."""
    text = str(value if value is not None else "").strip()
    if field in ("content_type", "extension"):
        text = text.lower()
    if field == "extension" and text and not text.startswith("."):
        text = "." + text
    return text


@dataclass(frozen=True)
class Table:
    field: str
    #: value -> outcome
    outcomes: dict[str, str]

    def outcome_of(self, facts: dict) -> str:
        return self.outcomes.get(normal(self.field, facts.get(self.field)), OTHER)

    def values_of(self, outcome: str) -> list[str]:
        """The values that send a file down `outcome`; for `other`, every
        value — it receives what none of them names."""
        if outcome == OTHER:
            return sorted(self.outcomes)
        return sorted(v for v, o in self.outcomes.items() if o == outcome)


def _rules(params: dict | None) -> list[dict]:
    return [r for r in ((params or {}).get("rules") or []) if isinstance(r, dict)]


def table(params: dict | None) -> Table:
    """The routing table of a router's parameters. Lenient — a graph with
    problems is refused by `problems` before it computes; this reads what is
    there, the first rule's field and the first outcome a value names."""
    rules = _rules(params)
    field = next((str(r.get("field") or "") for r in rules if r.get("field")),
                 "content_type")
    outcomes: dict[str, str] = {}
    for rule in rules:
        value = normal(field, rule.get("value"))
        if value and rule.get("id") and value not in outcomes:
            outcomes[value] = str(rule["id"]).strip()
    return Table(field, outcomes)


def canonical(params: dict | None) -> dict:
    """The parameters as the router's own key reads them: the table, sorted.
    A table has no order, so writing its rows in another one is the same
    router and computes nothing again."""
    routes = table(params)
    return {**(params or {}),
            "rules": [{"id": o, "field": routes.field, "value": v}
                      for v, o in sorted(routes.outcomes.items())]}


def problems(node_id: str, params: dict | None) -> list[str]:
    """Why these rules are not an exclusive table over one fact of a file."""
    out: list[str] = []
    rules = _rules(params)
    fields = {str(r.get("field") or "") for r in rules}
    for field in sorted(fields - set(FIELDS)):
        out.append(f"{node_id}: a file router routes on one of"
                   f" {', '.join(FIELDS)}, not on {field or 'nothing'!r}")
    if len(fields & set(FIELDS)) > 1:
        out.append(f"{node_id}: a file router routes on ONE fact of a file,"
                   f" these rules name {', '.join(sorted(fields))}")
    seen: dict[str, str] = {}
    for rule in rules:
        outcome = str(rule.get("id") or "").strip()
        field = str(rule.get("field") or "")
        value = normal(field, rule.get("value"))
        if (rule.get("op") or "==") != "==":
            out.append(f"{node_id}: a file router compares by equality only,"
                       f" not by {rule.get('op')!r}")
        if not outcome or not value:
            out.append(f"{node_id}: every rule needs an outcome and a value")
            continue
        if outcome == OTHER:
            out.append(f"{node_id}: {OTHER!r} is what no rule names;"
                       f" a rule cannot send {value} there")
        if value in seen and seen[value] != outcome:
            out.append(f"{node_id}: {value} goes to one outcome, not to"
                       f" {seen[value]} and {outcome}")
        seen.setdefault(value, outcome)
    return out


def port_key(kind: str, params: dict | None, upstream: list[str],
             outcome: str) -> str:
    """What a step below the router folds in for the edge it hangs off: the
    router's kind and its own inputs, the fact, the outcome and the values
    routed down it — not the rest of the table."""
    routes = table(params)
    payload = json.dumps({"kind": kind, "up": sorted(upstream),
                          "field": routes.field, "outcome": outcome,
                          "values": routes.values_of(outcome)},
                         sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
