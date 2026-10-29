"""Independently verify a finished simulation run against the live engines and Odoo (W10.1).

The runner's own pass/fail is never trusted: every native decision is re-read from
the signing engine's audit log, and each bill's persisted state is re-read from Odoo.
Failure strings carry the scenario ID, receiver and check name only; they never
include response bodies, idempotency keys, chains or credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

from simulation.clients import IntegrationError, http_json

ENGINE_VARIABLES = {
    "Odoo": ("PORTAUTH_ENGINE_URL", "http://localhost:3200"),
    "Brenner": ("PORTAUTH_BRENNER_ENGINE_URL", "http://localhost:3400"),
}
ODOO_URL = ("PORTAUTH_ODOO_URL", "http://localhost:8069")
ADMIN_KEY = "PORTAUTH_FINANCE_ADMIN_KEY"
EXPECTED_DECISION = {"PERMIT": "allow", "DENY": "deny"}
UNSIGNED = "Audit record not yet signed"
AUDIT_READS = 5
AUDIT_RETRY_SECONDS = 0.5
TIMEOUT_SECONDS = 10


class UnreadableRun(Exception):
    """The run directory or one of its files cannot be read."""


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise UnreadableRun from None


def _read_summary(directory: Path) -> dict:
    summary = _read_json(directory / "summary.json")
    if not isinstance(summary, dict):
        raise UnreadableRun
    return summary


def _summary_scenario_ids(summary: Mapping) -> list[str]:
    scenarios = summary.get("scenarios")
    if not isinstance(scenarios, list):
        return []
    return [item["scenario_id"] for item in scenarios
            if isinstance(item, dict) and isinstance(item.get("scenario_id"), str) and item["scenario_id"]]


def _json_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def _start_checkpoints(directory: Path) -> dict[str, dict[tuple[str, str], str]]:
    """Map scenario -> (receiver, idempotency_key) -> logical checkpoint from START events."""
    mapping: dict[str, dict[tuple[str, str], str]] = {}
    try:
        lines = (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return mapping
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("status") != "START":
            continue
        checkpoint, receiver, key = event.get("checkpoint"), event.get("receiver"), event.get("idempotency_key")
        if all(isinstance(value, str) and value for value in (checkpoint, receiver, key)):
            logical = "pay" if checkpoint == "pay_repeat" else checkpoint
            mapping.setdefault(str(event.get("scenario")), {})[(receiver, key)] = logical
    return mapping


def _check_audit(engine_url: str, decision: Mapping, opener, sleeper) -> str | None:
    """Return a short reason when the signed audit record does not back the decision."""
    audit_id = decision.get("audit_record_id")
    if not isinstance(audit_id, str) or not audit_id:
        return "audit_record_id missing"
    expected = EXPECTED_DECISION.get(decision.get("status"))
    if expected is None:
        return "native status is neither PERMIT nor DENY"
    url = f"{engine_url}/audit/verify/{quote(audit_id, safe='')}"
    status, body = 0, None
    for attempt in range(AUDIT_READS):
        try:
            status, body = http_json(url, timeout=TIMEOUT_SECONDS, opener=opener)
        except IntegrationError:
            return "audit engine unreachable"
        unsigned = status == 200 and isinstance(body, dict) and body.get("error") == UNSIGNED
        if not unsigned:
            break
        if attempt < AUDIT_READS - 1:
            sleeper(AUDIT_RETRY_SECONDS)
    else:
        return "audit record never became signed"
    if status != 200 or not isinstance(body, dict):
        return "audit record not retrievable"
    if body.get("verified") is not True:
        return "audit record not verified"
    signed = body.get("signedFields")
    if not isinstance(signed, dict) or signed.get("decision") != expected:
        return "signed decision does not match native status"
    return None


def _read_bill(environ: Mapping[str, str], binding: Mapping, opener) -> tuple[dict | None, str]:
    key = environ.get(ADMIN_KEY)
    if not key:
        return None, "finance admin key not configured"
    bill_id, database = binding.get("bill_id"), binding.get("database")
    if type(bill_id) is not int or not isinstance(database, str) or not database:
        return None, "binding lacks bill_id or database"
    base = environ.get(ODOO_URL[0], ODOO_URL[1]).rstrip("/")
    try:
        status, body = http_json(
            f"{base}/json/2/account.move/read",
            {"ids": [bill_id], "fields": ["state", "amount_total", "amount_residual"]},
            {"Authorization": f"Bearer {key}", "X-Odoo-Database": database},
            timeout=TIMEOUT_SECONDS, opener=opener)
    except IntegrationError:
        return None, "Odoo unreachable"
    if status != 200 or not isinstance(body, list) or len(body) != 1 or not isinstance(body[0], dict):
        return None, "Odoo bill not readable"
    return body[0], ""


def _check_bill_state(bill: Mapping, committed: set[str]) -> str | None:
    try:
        total, residual = Decimal(str(bill["amount_total"])), Decimal(str(bill["amount_residual"]))
    except (KeyError, InvalidOperation):
        return "bill amounts unreadable"
    state = bill.get("state")
    if "pay" in committed:
        if state != "posted" or residual != 0:
            return "committed payment but bill is not posted and fully paid"
    elif "post" in committed:
        if state != "posted" or residual != total:
            return "payment not committed but bill is not posted and unpaid"
    elif state != "draft":
        return "nothing committed but bill is not draft"
    return None


def verify_run(directory: Path, *, environ: Mapping[str, str], opener=None, sleeper=time.sleep) -> list[str]:
    directory = Path(directory)
    failures: list[str] = []
    try:
        summary = _read_summary(directory)
    except UnreadableRun:
        return ["run: summary.json unreadable"]
    total, passed = summary.get("total"), summary.get("passed")
    if type(total) is not int or total <= 0 or passed != total:
        failures.append("run: summary does not show every scenario passed")

    expected_ids = _summary_scenario_ids(summary)
    if not expected_ids:
        failures.append("run: summary lists no scenarios")
    evidence_files = _json_files(directory / "evidence")
    binding_files = _json_files(directory / "private")
    with_evidence = {path.stem for path in evidence_files}
    with_binding = {path.stem for path in binding_files}
    for scenario in sorted(set(expected_ids) | with_evidence | with_binding):
        if scenario not in with_evidence:
            failures.append(f"{scenario}: evidence missing")
        if scenario not in with_binding:
            failures.append(f"{scenario}: binding missing")

    checkpoints = _start_checkpoints(directory)
    committed: dict[str, set[str]] = {}
    audit_owner: dict[str, tuple] = {}
    for path in evidence_files:
        scenario = path.stem
        try:
            decisions = _read_json(path).get("decisions")
        except (UnreadableRun, AttributeError):
            decisions = None
        if not isinstance(decisions, list):
            failures.append(f"{scenario}: evidence unreadable")
            continue
        if not decisions:
            failures.append(f"{scenario}: evidence has no decisions")
            continue
        for decision in decisions:
            if not isinstance(decision, dict):
                failures.append(f"{scenario}: evidence decision malformed")
                continue
            receiver = decision.get("receiver")
            variable = ENGINE_VARIABLES.get(receiver)
            if variable is None:
                failures.append(f"{scenario}: unknown receiver audit")
                continue
            if decision.get("status") == "DENY" and decision.get("outcome") == "committed":
                failures.append(f"{scenario} {receiver}: decision: denied action was executed")
            audit_id = decision.get("audit_record_id")
            if isinstance(audit_id, str) and audit_id:
                owner = (receiver, decision.get("idempotency_key"))
                if audit_owner.setdefault(audit_id, owner) != owner:
                    failures.append(f"{scenario} {receiver}: audit: audit_record_id reused by a different decision")
            engine = environ.get(variable[0], variable[1]).rstrip("/")
            reason = _check_audit(engine, decision, opener, sleeper)
            if reason:
                failures.append(f"{scenario} {receiver}: audit: {reason}")
            checkpoint = checkpoints.get(scenario, {}).get((receiver, decision.get("idempotency_key")))
            if checkpoint and receiver == "Odoo" and decision.get("outcome") == "committed":
                committed.setdefault(scenario, set()).add(checkpoint)

    for path in binding_files:
        scenario = path.stem
        try:
            binding = _read_json(path)
        except UnreadableRun:
            binding = None
        if not isinstance(binding, dict):
            failures.append(f"{scenario} Odoo: state: binding unreadable")
            continue
        bill, problem = _read_bill(environ, binding, opener)
        if bill is None:
            failures.append(f"{scenario} Odoo: state: {problem}")
            continue
        reason = _check_bill_state(bill, committed.get(scenario, set()))
        if reason:
            failures.append(f"{scenario} Odoo: state: {reason}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args(argv)
    directory = args.run_directory
    try:
        _read_summary(directory)
    except UnreadableRun:
        print(f"cannot read a run summary from {directory}", file=sys.stderr)
        return 2
    failures = verify_run(directory, environ=os.environ)
    for failure in failures:
        print("FAIL " + failure, file=sys.stderr)
    if failures:
        return 1
    print("verified: signed audit records and Odoo bill state match the run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
