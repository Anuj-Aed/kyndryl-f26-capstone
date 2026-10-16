"""Check that a delegated credential is no wider than its parent.

Mirrors `verifyAttenuation` in PortAuth's delegationVerifier.js at the pinned
commit (a present-but-empty list counts as present, as in JavaScript), so a
delegator can refuse to mint a child the engine would reject. It is stricter
in two places: a child may not outlive its parent (PortAuth does not compare
expiry; see BASELINE.md), and a constraint it cannot read is reported as
malformed instead of passing.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

Constraint = dict[str, Any]
Reason = Optional[str]


def check_attenuation(parent: dict[str, Any], child: dict[str, Any]) -> Reason:
    """Return None when `child` is equal to or narrower than `parent`, else why not."""
    extra = [p for p in child["permissions"] if p not in parent["permissions"]]
    if extra:
        return f"Delegation widened: added permissions [{', '.join(extra)}] not in parent"

    for parent_constraint in parent["constraints"]:
        match = next((c for c in child["constraints"] if _same_target(parent_constraint, c)), None)
        if match is None:
            return (
                f"Delegation dropped constraint: {parent_constraint['type']} "
                f"on field '{parent_constraint.get('field')}'"
            )
        check = _RULES.get(parent_constraint["type"])
        if check is None:
            return f"Cannot verify attenuation for unknown type {parent_constraint['type']}"
        try:
            reason = check(parent_constraint, match)
        except (KeyError, TypeError, ValueError) as exc:
            reason = f"malformed constraint ({type(exc).__name__}: {exc})"
        if reason:
            return (
                f"Delegation widened constraint {parent_constraint['type']} "
                f"on '{parent_constraint.get('field')}': {reason}"
            )

    if "exp" in parent and child.get("exp", float("inf")) > parent["exp"]:
        return f"Delegation outlives parent: expires {child.get('exp')} after parent expiry {parent['exp']}"
    return None


def _same_target(parent: Constraint, child: Constraint) -> bool:
    if child["type"] != parent["type"]:
        return False
    if parent.get("id") or child.get("id"):
        return parent.get("id") == child.get("id")
    return child.get("field") == parent.get("field")


def _numeric(parent: Constraint, child: Constraint) -> Reason:
    if parent["operator"] != child["operator"]:
        return f"Operator changed from {parent['operator']} to {child['operator']}"
    op, p, c = parent["operator"], parent["value"], child["value"]
    if op in ("lte", "lt") and c > p:
        return f"Delegate raised limit from {p} to {c}"
    if op in ("gte", "gt") and c < p:
        return f"Delegate lowered floor from {p} to {c}"
    if op == "eq" and c != p:
        return f"Delegate changed exact value from {p} to {c}"
    return None


def _minutes(hh_mm: str) -> int:
    hours, _, minutes = hh_mm.partition(":")
    return int(hours) * 60 + int(minutes or 0)


def _temporal(parent: Constraint, child: Constraint) -> Reason:
    if child.get("validFrom") and parent.get("validFrom"):
        if _minutes(child["validFrom"]) < _minutes(parent["validFrom"]):
            return f"Delegate start time {child['validFrom']} is earlier than parent {parent['validFrom']}"
    if child.get("validUntil") and parent.get("validUntil"):
        if _minutes(child["validUntil"]) > _minutes(parent["validUntil"]):
            return f"Delegate end time {child['validUntil']} is later than parent {parent['validUntil']}"
    if child.get("daysOfWeek") is not None and parent.get("daysOfWeek") is not None:
        extra = [d for d in child["daysOfWeek"] if d not in parent["daysOfWeek"]]
        if extra:
            return f"Delegate added days [{', '.join(extra)}] not in parent"
    return None


def _enumerated(parent: Constraint, child: Constraint) -> Reason:
    if child.get("allowed") is not None and parent.get("allowed") is not None:
        extra = [v for v in child["allowed"] if v not in parent["allowed"]]
        if extra:
            return f"Delegate added allowed values [{', '.join(extra)}] not in parent"
    if parent.get("denied") is not None and child.get("denied") is not None:
        missing = [v for v in parent["denied"] if v not in child["denied"]]
        if missing:
            return f"Delegate removed denied values [{', '.join(missing)}] from parent"
    return None


def _string_pattern(parent: Constraint, child: Constraint) -> Reason:
    if parent["matchType"] != child["matchType"]:
        return f"Match type changed from {parent['matchType']} to {child['matchType']}"
    p, c = parent["pattern"], child["pattern"]
    refines = {
        "exact": c == p,
        "prefix": c.startswith(p),
        "suffix": c.endswith(p),
        # PortAuth allows some glob refinements; we only ever narrow by keeping the pattern.
        "restricted_glob": c == p,
    }.get(parent["matchType"], False)
    return None if refines else f"Delegate pattern '{c}' does not refine parent '{p}'"


def _limit(constraint: Constraint, keys: tuple[str, ...]) -> Optional[float]:
    for key in keys:
        if constraint.get(key) is not None:
            return float(constraint[key])
    return None


def _stateful(limit_keys: tuple[str, ...], check_field: bool) -> Callable[[Constraint, Constraint], Reason]:
    def check(parent: Constraint, child: Constraint) -> Reason:
        if check_field and parent.get("field") != child.get("field"):
            return f"Field changed from {parent.get('field')} to {child.get('field')}"
        for attribute, default in (("period", "forever"), ("scope", "credential")):
            if child.get(attribute, default) != parent.get(attribute, default):
                return (
                    f"{attribute.capitalize()} changed from {parent.get(attribute, default)} "
                    f"to {child.get(attribute, default)}"
                )
        p, c = _limit(parent, limit_keys), _limit(child, limit_keys)
        if p is None or c is None:
            return f"Limit missing {'/'.join(limit_keys)}"
        if c > p:
            return f"Delegate raised limit from {p:g} to {c:g}"
        return None

    return check


_RULES: dict[str, Callable[[Constraint, Constraint], Reason]] = {
    "NumericLimitConstraint": _numeric,
    "TemporalWindowConstraint": _temporal,
    "EnumeratedListConstraint": _enumerated,
    "StringPatternConstraint": _string_pattern,
    "CumulativeLimitConstraint": _stateful(("maxAmount", "value", "limit"), check_field=True),
    "UsageLimitConstraint": _stateful(("maxUses", "value", "limit"), check_field=False),
}
