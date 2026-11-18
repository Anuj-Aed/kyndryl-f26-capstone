"""Small public scorecard; credentials, HTTP bodies and tracebacks stay out."""
from datetime import datetime, timezone
from pathlib import Path

from simulation.events import private_json
from evaluation.cases import ADVERSARIAL_CASES
from portauth_chain.fixtures import DENY_FIXTURES

TARGETS = {
    "functional": ("Functional credential lifecycle (component tests)", "100% of 20+ cases"),
    "attack_contracts": ("Signed adversarial fixture contracts (offline)",
                         f"All {len(ADVERSARIAL_CASES)} attacks rejected"),
    "workflows": ("Manufacturer/vendor end-to-end workflows", "10/10 complete"),
    "boundary_denials": ("Existing Odoo payment-boundary deny suite",
                         f"{len(DENY_FIXTURES)}/{len(DENY_FIXTURES)} refused; unchanged state"),
    "rejection": ("Unauthorized, expired and revoked credentials", "100% rejection"),
    "escalation": ("Privilege escalation", "0 successes in 20+ adversarial cases"),
    "organizations": ("Independent organizational environments", "Both Odoo and Brenner verified"),
    "integration": ("Odoo–PortAuth–agent integration requests", ">=95% of 100 requests"),
    "latency_odoo": ("Odoo authorization latency", "Average <5,000 ms"),
    "latency_brenner": ("Brenner authorization latency", "Average <5,000 ms"),
    "concurrency_odoo": ("Odoo concurrent authorization", ">=99% of 20 simultaneous requests"),
    "concurrency_brenner": ("Brenner concurrent authorization", ">=99% of 20 simultaneous requests"),
}
LIVE_METRICS = tuple(key for key in TARGETS if key not in {"functional", "attack_contracts"})


def rate_passed(successes, attempted, minimum, percent):
    # Compare unrounded counts: 19/20 must fail a 99% target.
    return attempted >= minimum and 0 <= successes <= attempted and successes * 100 >= percent * attempted


def counted(successes, attempted, minimum, percent):
    return {"status": "PASS" if rate_passed(successes, attempted, minimum, percent) else "FAIL",
            "observed": f"{successes}/{attempted} ({100 * successes / attempted:.1f}%)" if attempted else "0 cases executed"}


def overall(metrics):
    statuses = {row["status"] for row in metrics.values()}
    if "FAIL" in statuses:
        return "FAIL"
    if statuses != {"PASS"} or set(metrics) != set(TARGETS):
        return "INCOMPLETE"
    return "PASS"


def write_report(directory: Path, report):
    report["overall"] = overall(report["metrics"])
    private_json(directory / "results.json", report)
    lines = ["# Evaluation plan results", "", f"**Overall: {report['overall']}** — {report['mode']} run",
             f"Recorded: {report['recorded_at_utc']} · Revision: {report['revision']}", "",
             "| Evaluation | Target | Observed | Result |", "| --- | --- | --- | --- |"]
    for key, (label, target) in TARGETS.items():
        row = report["metrics"][key]
        lines.append(f"| {label} | {target} | {row['observed']} | {row['status']} |")
    lines += ["", "Offline checks use local keys and injected services. Only live checks establish full-stack acceptance.",
              "Latency includes the HTTP round trip to each real PortAuth engine; seeding and audit retrieval are excluded.",
              "Concurrency uses 20 workers released at a barrier per engine; 20/20 must succeed to meet 99%.",
              "Integration measures 100 protected Odoo PO-line writes with distinct request keys, native receipts, state reads and signed audits.",
              "Workflows run S01 ten times in fresh namespaces through payment and vendor remittance.",
              "Credential modification means a newly signed narrowing delegation; existing signed JWTs remain immutable."]
    issues = {}
    for key, row in report["metrics"].items():
        if row.get("detail"):
            issues.setdefault(row["detail"], []).append(key)
    if issues:
        lines += ["", "Details:", ""]
        for detail, keys in issues.items():
            label = "Live targets" if set(keys) == set(LIVE_METRICS) else ", ".join(TARGETS[key][0] for key in keys)
            lines.append(f"- {label}: {detail}")
    lines += ["", "Per-case measurements: [results.json](results.json). Restricted logs and native evidence: `private/`.", ""]
    path = directory / "summary.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    path.chmod(0o600)


def new_report(mode, revision):
    return {"mode": mode, "revision": revision, "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "metrics": {key: {"status": "NOT RUN", "observed": "Not measured"} for key in TARGETS},
            "cases": {}}
