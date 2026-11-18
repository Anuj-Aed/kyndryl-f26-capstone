"""Compare native evidence and persisted state against reviewer-owned expectations."""

from __future__ import annotations

import csv
import os
from pathlib import Path

from simulation.events import private_json
from simulation.validate import COUNTS


def evaluate(task, expected, evidence):
    rows = []
    decisions = evidence.get("decisions", [])
    actual = {a["checkpoint"]: a for a in task.actions}
    for item in expected:
        action = actual.get(item["checkpoint"])
        failures = []
        if not action:
            failures.append("checkpoint did not run")
        else:
            if action["status"] != item["expected_status"]:
                failures.append("unexpected authorization verdict")
            if action["constraint"] != item["expected_constraint"]:
                failures.append("unexpected constraint/verification reason")
            for field in COUNTS:
                if action["after"][field] != int(item["expected_" + field]):
                    failures.append(field + " mismatch")
            native = [d for d in decisions if d.get("receiver") == action["receiver"]
                      and d.get("idempotency_key") == action["idempotency_key"]]
            if len(native) != 1:
                failures.append("expected exactly one native logical decision")
            else:
                record = native[0]
                for field in ("status", "constraint", "decision_id", "audit_record_id", "outcome"):
                    if record.get(field) != action[field]:
                        failures.append("native evidence mismatch: " + field)
                if action["receiver"] == "Odoo":
                    attempts = record.get("attempts", [])
                    if (not attempts or (attempts[-1].get("outcome") != action["outcome"]
                            and not (action["outcome"] == "committed" and attempts[-1].get("outcome") == "replayed"
                                     and any(a.get("outcome") == "committed" for a in attempts[:-1])))):
                        failures.append("missing or inconsistent native attempt outcome")
        rows.append({"scenario_id": task.id, "checkpoint": item["checkpoint"],
                     "expected_status": item["expected_status"], "actual_status": action["status"] if action else "MISSING",
                     "expected_constraint": item["expected_constraint"], "actual_constraint": action["constraint"] if action else "",
                     "passed": not failures, "failure": "; ".join(failures),
                     "decision_id": action["decision_id"] if action else "", "audit_record_id": action["audit_record_id"] if action else "",
                     **{field: action["after"][field] if action else "" for field in COUNTS}})
    unexpected = set(actual) - {e["checkpoint"] for e in expected}
    if unexpected:
        rows.append({"scenario_id": task.id, "checkpoint": ",".join(sorted(unexpected)), "expected_status": "NONE",
                     "actual_status": "UNEXPECTED", "passed": False, "failure": "unexpected business actions executed"})
    # Evidence at two receivers must correspond to the exact same credential bytes.
    for first, second in (("amend", "accept"), ("pay", "remit")):
        if first in actual and second in actual and actual[first]["chain_digest"] != actual[second]["chain_digest"]:
            rows.append({"scenario_id": task.id, "checkpoint": second, "passed": False, "failure": "receivers did not see identical chains"})
    if "pay_repeat" in actual:
        first, repeated = actual["pay"], actual["pay_repeat"]
        if (first["idempotency_key"] != repeated["idempotency_key"] or first["decision_id"] != repeated["decision_id"]
                or repeated["after"]["payment_decision_count"] != 1):
            rows.append({"scenario_id": task.id, "checkpoint": "pay_repeat", "passed": False, "failure": "duplicate logical payment decision"})
    return rows


def write_report(directory: Path, rows, scenarios):
    columns = ["scenario_id", "checkpoint", "expected_status", "actual_status", "expected_constraint", "actual_constraint",
               "decision_seconds", "passed", "failure", "decision_id", "audit_record_id", *COUNTS]
    fd = os.open(directory / "results.csv", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    passed = sum(s["passed"] for s in scenarios)
    summary = {"passed": passed, "total": len(scenarios), "scenarios": scenarios}
    private_json(directory / "summary.json", summary)
    lines = ["# Caldwell × Brenner simulation", "", f"{passed}/{len(scenarios)} scenarios passed.", "",
             "Results refer to live service responses, native evidence, and persisted business state.", "",
             "| Scenario | Result | Detail |", "| --- | --- | --- |"]
    for scenario in scenarios:
        lines.append(f"| {scenario['scenario_id']} | {'PASS' if scenario['passed'] else 'FAIL'} | {scenario['detail']} |")
    lines += ["", "Checkpoint results: [results.csv](results.csv). Native exports: `evidence/` (restricted).",
              "Timeline: run `python3 -m simulation.watch <this-run-directory>`.", ""]
    fd = os.open(directory / "summary.md", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    return passed == len(scenarios) and bool(scenarios)
