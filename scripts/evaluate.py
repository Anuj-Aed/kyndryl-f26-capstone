"""Run the evaluation plan and write a concise summary.md scorecard.

Default: full live evaluation against the configured, isolated development stack.
Use --offline for component checks only; live targets remain explicitly NOT RUN.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import unittest
from uuid import uuid4

from evaluation.cases import ADVERSARIAL_CASES
from evaluation.report import LIVE_METRICS, counted, new_report, write_report
from portauth_chain.fixtures import DENY_FIXTURES
from simulation.events import print_progress

ROOT = Path(__file__).resolve().parents[1]
FUNCTIONAL_MODULES = (
    "tests.test_issue_root", "tests.test_profiles", "tests.test_wallet",
    "tests.test_chain_integration", "tests.test_brenner",
)
SIGNED_ATTACKS = len(ADVERSARIAL_CASES)
BOUNDARY_CASES = len(DENY_FIXTURES)
ATTACK_EVALUATIONS = SIGNED_ATTACKS * 2
REVOCATION_EVALUATIONS = 4
REJECTION_EVALUATIONS = ATTACK_EVALUATIONS + REVOCATION_EVALUATIONS + BOUNDARY_CASES


class CaseResults(unittest.TextTestResult):
    """Record individual cases without placing assertion text in public results."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = {}

    def startTest(self, test):
        super().startTest(test)
        self.cases[test.id()] = {"case": test.id(), "passed": False}

    def addSuccess(self, test):
        super().addSuccess(test)
        self.cases[test.id()]["passed"] = True


def component_tests(modules, log, minimum):
    suite = unittest.TestLoader().loadTestsFromNames(modules)
    result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=CaseResults).run(suite)
    rows = list(result.cases.values())
    metric = counted(sum(row["passed"] for row in rows), result.testsRun, minimum, 100)
    # setUpClass/tearDownClass errors can exist without a failing test method.
    if not result.wasSuccessful() or result.skipped or result.expectedFailures:
        metric["status"] = "FAIL"
    if metric["status"] == "FAIL":
        metric["detail"] = "See private/run.log for failed, skipped, missing or errored cases."
    return metric, rows


def boundary_denials(directory):
    from scripts.verify_live_run import verify_run
    from simulation.tests.live_deny_suite import main as deny_main
    name = "boundary-" + uuid4().hex[:12]
    code = deny_main(["--output", str(directory), "--run-id", name])
    run_dir = directory / name
    results = {}
    if (run_dir / "results.csv").is_file():
        with (run_dir / "results.csv").open(encoding="utf-8", newline="") as stream:
            results = {row["checkpoint"]: row["passed"] == "True" for row in csv.DictReader(stream)}
    rows = [{"case": fixture.name, "passed": results.get(fixture.name, False)} for fixture in DENY_FIXTURES]
    metric = counted(sum(r["passed"] for r in rows), len(rows), BOUNDARY_CASES, 100)
    if code != 0 or verify_run(run_dir, environ=os.environ):
        metric["status"] = "FAIL"
        metric["detail"] = "Boundary execution or independent audit/state verification failed; see private/run.log."
        for row in rows:
            row["passed"] = False
    return metric, rows


def run_live(directory, log, record):
    from evaluation import live
    from scripts.integration_env import check_dependencies
    from simulation.clients import LiveBackend

    try:
        if check_dependencies():
            raise RuntimeError("Missing integration providers")
        if len(set(live.engine_urls().values())) != 2:
            raise RuntimeError("Duplicate engine endpoints")
        backend = LiveBackend()
        metadata = backend.preflight()
    except Exception as exc:
        # Never include raw provider/HTTP exception messages: they can contain secrets.
        for key in LIVE_METRICS:
            record(key, {"status": "BLOCKED", "observed": "Live preflight unavailable",
                         "detail": f"{type(exc).__name__}; start the integrated stack and source keys.env and integration.env."}, [])
        return 2

    def stage(name, function):
        print_progress(f"Evaluating {name}...")
        try:
            metric, rows = function()
            record(name, metric, rows)
            return rows
        except Exception as exc:
            record(name, {"status": "FAIL", "observed": "Stage did not finish",
                          "detail": f"{type(exc).__name__}; inspect restricted evidence before retrying uncertain actions."}, [])
            return []

    def stage_dir(name):
        path = directory / "private" / name
        path.mkdir(mode=0o700)
        return path

    stage("workflows", lambda: live.workflows(stage_dir("workflows"), log))
    stage("integration", lambda: live.integration(backend, metadata, stage_dir("integration")))
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        boundary = stage("boundary_denials", lambda: boundary_denials(stage_dir("boundary")))

    attacks, controls = [], {}
    print_progress(f"Evaluating {SIGNED_ATTACKS} signed attacks at both organizations...")
    try:
        attacks, controls = live.attacks(backend, metadata, stage_dir("attacks"))
        metric = counted(sum(r["passed"] for r in attacks), len(attacks), ATTACK_EVALUATIONS, 100)
        permits = sum(r["unexpected_permit"] for r in attacks)
        metric["observed"] = (f"{permits} unexpected permits; {sum(r['passed'] for r in attacks)}/"
                              f"{ATTACK_EVALUATIONS} verified denials ({SIGNED_ATTACKS} distinct attacks)")
        record("escalation", metric, attacks)
    except Exception as exc:
        record("escalation", {"status": "FAIL", "observed": "Adversarial stage did not finish",
                              "detail": type(exc).__name__}, [])

    revoked = []
    print_progress("Evaluating root/child revocation at both business receivers...")
    try:
        revoked = live.revocations(backend, metadata, stage_dir("revocations"))
    except Exception as exc:
        record("rejection", {"status": "FAIL", "observed": "Revocation stage did not finish",
                             "detail": type(exc).__name__}, attacks + boundary)
    else:
        rows = attacks + revoked + boundary
        # Every attack at two engines, two revocations at two receivers, and every boundary case.
        record("rejection", counted(sum(r["passed"] for r in rows), len(rows), REJECTION_EVALUATIONS, 100), rows)
    org_rows = [{"case": name, "passed": controls.get(name, False)
                 and sum(r["organization"] == name and r["passed"] for r in attacks + revoked)
                 == SIGNED_ATTACKS + 2}
                for name in ("odoo", "brenner")]
    record("organizations", counted(sum(r["passed"] for r in org_rows), 2, 2, 100), org_rows)
    print_progress("Measuring real authorization latency and 20 simultaneous requests per engine...")
    try:
        live.performance(backend, metadata, stage_dir("performance"), record)
    except Exception as exc:
        # Retain completed metrics; fail only those not recorded before the error.
        for key in ("latency_odoo", "latency_brenner", "concurrency_odoo", "concurrency_brenner"):
            if key not in record.completed:
                record(key, {"status": "FAIL", "observed": "Performance stage did not finish", "detail": type(exc).__name__}, [])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="run only component checks; live targets stay NOT RUN")
    parser.add_argument("--output", type=Path, default=ROOT / ".portauth" / "evaluation", help="parent directory for fresh, timestamped runs")
    args = parser.parse_args(argv)
    os.chdir(ROOT)  # Existing tests and Docker/bridge helpers resolve repository-relative files.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    directory = args.output.resolve() / stamp
    directory.mkdir(parents=True, mode=0o700)
    (directory / "private").mkdir(mode=0o700)
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True).stdout.strip() or "unknown"
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, text=True, capture_output=True).stdout.strip()
    report = new_report("offline" if args.offline else "live", revision + (" + working tree changes" if dirty else ""))

    def record(key, metric, rows):
        report["metrics"][key] = metric
        report["cases"][key] = rows
        record.completed.add(key)
        write_report(directory, report)
    record.completed = set()
    write_report(directory, report)  # Even an interrupted run has an explicit incomplete scorecard.
    print_progress(f"Evaluation report: {directory / 'summary.md'}")
    code = 0
    fd = os.open(directory / "private" / "run.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as log:
            print_progress("Running existing credential lifecycle/component tests...")
            record("functional", *component_tests(FUNCTIONAL_MODULES, log, 20))
            print_progress("Running signed adversarial fixture contracts...")
            metric, rows = component_tests(("tests.test_evaluation_cases",), log, SIGNED_ATTACKS + 1)
            metric["observed"] += f"; {SIGNED_ATTACKS} attacks + valid-chain control"
            record("attack_contracts", metric, rows)
            if not args.offline:
                code = run_live(directory, log, record)
    except KeyboardInterrupt:
        code = 130
    finally:
        write_report(directory, report)
        print_progress(f"Overall: {report['overall']}. Read {directory / 'summary.md'}")
    if code == 130:
        return code
    if any(row["status"] == "FAIL" for row in report["metrics"].values()):
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
