"""Regression tests for acceptance thresholds, evidence requirements and reporting."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
import unittest
from unittest.mock import Mock, patch

from evaluation import live
from evaluation.cases import ADVERSARIAL_CASES
from evaluation.report import LIVE_METRICS, TARGETS, counted, overall
from portauth_chain.authorization import AuthorizationResult
from portauth_chain.fixtures import DENY_FIXTURES
from scripts import evaluate
from simulation.clients import ActionResult, IntegrationError

SIGNED_ATTACKS = len(ADVERSARIAL_CASES)
ATTACK_CONTRACTS = SIGNED_ATTACKS + 1
BOUNDARY_CASES = len(DENY_FIXTURES)
TOTAL_REJECTIONS = SIGNED_ATTACKS * 2 + 4 + BOUNDARY_CASES


def permit():
    return AuthorizationResult(True, "audit-1", http_status=200,
                               response={"decision": "allow", "auditRecordId": "audit-1"})


class ThresholdTests(unittest.TestCase):
    def test_integration_threshold_and_denominator(self):
        self.assertEqual(counted(95, 100, 100, 95)["status"], "PASS")
        self.assertEqual(counted(94, 100, 100, 95)["status"], "FAIL")
        self.assertEqual(counted(99, 99, 100, 95)["status"], "FAIL")

    def test_twenty_concurrent_requires_all_twenty(self):
        self.assertEqual(counted(20, 20, 20, 99)["status"], "PASS")
        self.assertEqual(counted(19, 20, 20, 99)["status"], "FAIL")

    def test_functional_requires_twenty_and_no_failures(self):
        for good, total in ((19, 19), (20, 21), (0, 0)):
            self.assertEqual(counted(good, total, 20, 100)["status"], "FAIL")
        self.assertEqual(counted(20, 20, 20, 100)["status"], "PASS")

    def test_full_acceptance_cannot_pass_with_missing_or_blocked_targets(self):
        metrics = {key: {"status": "PASS"} for key in TARGETS}
        self.assertEqual(overall(metrics), "PASS")
        for status in ("NOT RUN", "BLOCKED"):
            metrics["workflows"]["status"] = status
            self.assertEqual(overall(metrics), "INCOMPLETE")
        del metrics["workflows"]
        self.assertEqual(overall(metrics), "INCOMPLETE")
        metrics["functional"]["status"] = "FAIL"
        self.assertEqual(overall(metrics), "FAIL")


class ComponentCountingTests(unittest.TestCase):
    def run_cases(self, case):
        suite = unittest.TestLoader().loadTestsFromTestCase(case)
        with patch.object(unittest.TestLoader, "loadTestsFromNames", return_value=suite):
            return evaluate.component_tests(("example",), io.StringIO(), 1)

    def test_skipped_cases_cannot_satisfy_pass_rate(self):
        class Skipped(unittest.TestCase):
            @unittest.skip("dependency missing")
            def test_one(self):
                pass
        metric, rows = self.run_cases(Skipped)
        self.assertEqual(metric["status"], "FAIL")
        self.assertFalse(rows[0]["passed"])

    def test_failed_subtest_is_not_counted_as_success(self):
        class Subtest(unittest.TestCase):
            def test_one(self):
                with self.subTest("denial"):
                    self.fail("private token must not appear in report")
        metric, rows = self.run_cases(Subtest)
        self.assertEqual(metric["status"], "FAIL")
        self.assertFalse(rows[0]["passed"])
        self.assertNotIn("private token", json.dumps(rows))

    def test_class_cleanup_error_fails_even_after_green_test_methods(self):
        class CleanupError(unittest.TestCase):
            def test_one(self):
                pass

            @classmethod
            def tearDownClass(cls):
                raise RuntimeError("private-key-value")
        metric, _ = self.run_cases(CleanupError)
        self.assertEqual(metric["status"], "FAIL")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)

    def invoke(self, *args):
        with redirect_stdout(io.StringIO()):
            code = evaluate.main(["--output", str(self.output), *args])
        [report_path] = self.output.glob("*/results.json")
        return code, json.loads(report_path.read_text()), report_path.parent

    def test_offline_run_marks_every_live_target_not_run(self):
        with patch.object(evaluate, "component_tests", return_value=(counted(ATTACK_CONTRACTS, ATTACK_CONTRACTS, 20, 100), [])), \
                patch.object(evaluate, "run_live") as run_live:
            code, report, directory = self.invoke("--offline")
        self.assertEqual(code, 0)
        run_live.assert_not_called()
        self.assertEqual(report["overall"], "INCOMPLETE")
        self.assertTrue(all(report["metrics"][key]["status"] == "NOT RUN" for key in LIVE_METRICS))
        self.assertIn("| Evaluation | Target | Observed | Result |", (directory / "summary.md").read_text())

    def test_preflight_problem_writes_blocked_report_and_exits_two_without_secrets(self):
        with patch.object(evaluate, "component_tests", return_value=(counted(ATTACK_CONTRACTS, ATTACK_CONTRACTS, 20, 100), [])), \
                patch("scripts.integration_env.check_dependencies", return_value=[]), \
                patch("simulation.clients.LiveBackend") as backend:
            backend.return_value.preflight.side_effect = IntegrationError("Bearer private-credential")
            code, report, directory = self.invoke()
        self.assertEqual(code, 2)
        self.assertEqual(report["overall"], "INCOMPLETE")
        self.assertTrue(all(report["metrics"][key]["status"] == "BLOCKED" for key in LIVE_METRICS))
        for name in ("summary.md", "results.json"):
            self.assertNotIn("private-credential", (directory / name).read_text())

    def test_component_failure_exits_one(self):
        with patch.object(evaluate, "component_tests",
                          return_value=(counted(ATTACK_CONTRACTS - 1, ATTACK_CONTRACTS, 20, 100), [])):
            code, report, _ = self.invoke("--offline")
        self.assertEqual(code, 1)
        self.assertEqual(report["overall"], "FAIL")

    def test_interrupt_still_leaves_an_incomplete_report(self):
        with patch.object(evaluate, "component_tests", side_effect=KeyboardInterrupt):
            code, report, _ = self.invoke("--offline")
        self.assertEqual(code, 130)
        self.assertEqual(report["overall"], "INCOMPLETE")

    def test_boundary_export_failure_cannot_be_reported_as_successful_rejection(self):
        def deny_run(args):
            run_dir = Path(args[1]) / args[3]
            run_dir.mkdir(parents=True)
            from portauth_chain.fixtures import DENY_FIXTURES
            (run_dir / "results.csv").write_text("checkpoint,passed\n" + "".join(f"{f.name},True\n" for f in DENY_FIXTURES))
            return 1
        with patch("simulation.tests.live_deny_suite.main", side_effect=deny_run):
            metric, rows = evaluate.boundary_denials(self.output)
        self.assertEqual(metric["status"], "FAIL")
        self.assertEqual(len(rows), BOUNDARY_CASES)
        self.assertFalse(any(row["passed"] for row in rows))

    def test_complete_live_orchestration_and_failed_stage_preserves_other_results(self):
        attacks = [{"case": str(n), "organization": org, "passed": True, "unexpected_permit": False}
                   for org in ("odoo", "brenner") for n in range(SIGNED_ATTACKS)]
        revoked = [{"case": str(n), "organization": org, "passed": True}
                   for org in ("odoo", "brenner") for n in range(2)]

        def performance(backend, metadata, directory, record):
            for key in ("latency_odoo", "latency_brenner", "concurrency_odoo", "concurrency_brenner"):
                record(key, {"status": "PASS", "observed": "verified test measurement"}, [])

        for fails in (False, True):
            with self.subTest(integration_failure=fails), TemporaryDirectory() as output:
                self.output = Path(output)
                with patch.object(evaluate, "component_tests", return_value=(counted(ATTACK_CONTRACTS, ATTACK_CONTRACTS, 20, 100), [])), \
                        patch("scripts.integration_env.check_dependencies", return_value=[]), \
                        patch("simulation.clients.LiveBackend"), \
                        patch.object(live, "engine_urls", return_value={"odoo": "http://one", "brenner": "http://two"}), \
                        patch.object(live, "workflows", return_value=(counted(10, 10, 10, 100), [])), \
                        patch.object(live, "integration", side_effect=RuntimeError("secret") if fails else None,
                                     return_value=(counted(100, 100, 100, 95), [])), \
                        patch.object(evaluate, "boundary_denials",
                                     return_value=(counted(BOUNDARY_CASES, BOUNDARY_CASES, BOUNDARY_CASES, 100),
                                     [{"case": str(n), "passed": True} for n in range(BOUNDARY_CASES)])), \
                        patch.object(live, "attacks", return_value=(attacks, {"odoo": True, "brenner": True})), \
                        patch.object(live, "revocations", return_value=revoked), \
                        patch.object(live, "performance", side_effect=performance):
                    code, report, directory = self.invoke()
                self.assertEqual(code, 1 if fails else 0)
                self.assertEqual(report["overall"], "FAIL" if fails else "PASS")
                self.assertEqual(report["metrics"]["concurrency_brenner"]["status"], "PASS")
                self.assertEqual(report["metrics"]["rejection"]["observed"],
                                 f"{TOTAL_REJECTIONS}/{TOTAL_REJECTIONS} (100.0%)")
                self.assertNotIn("secret", (directory / "summary.md").read_text())


class LiveMeasurementContractTests(unittest.TestCase):
    def test_denial_without_a_signed_audit_or_with_wrong_reason_is_not_a_security_success(self):
        denied = AuthorizationResult(False, "audit-1", "credential_expired", http_status=403,
                                     response={"decision": "deny"})
        with patch.object(live, "_check_audit", return_value=None):
            self.assertTrue(live.verified("http://engine", denied, False, "credential_expired"))
            self.assertFalse(live.verified("http://engine", denied, False, "credential_revoked"))
            self.assertFalse(live.verified("http://engine", denied, True))
        with patch.object(live, "_check_audit", return_value="unsigned"):
            self.assertFalse(live.verified("http://engine", denied, False, "credential_expired"))
        outage = AuthorizationResult(False, error="verifier_unavailable")
        self.assertFalse(live.verified("http://engine", outage, False, "verifier_unavailable"))

    def test_actual_twenty_worker_overlap_and_one_failure_is_retained(self):
        inside = Barrier(20)
        lock = Lock()
        threads = set()

        def evaluate_call(*args):
            from threading import get_ident
            with lock:
                threads.add(get_ident())
                number = len(threads)
            inside.wait(timeout=10)  # Every call must overlap, or the test fails.
            if number == 20:
                raise TimeoutError("private network detail")
            return permit()

        with patch.object(live, "evaluate", side_effect=evaluate_call), \
                patch.object(live, "_check_audit", return_value=None):
            rows = live.authorization_samples("http://engine", ["signed.jwt"], {}, concurrent=True)
        self.assertEqual(len(threads), 20)
        self.assertEqual(len(rows), 20)
        self.assertEqual(sum(row["passed"] for row in rows), 19)
        self.assertNotIn("private network detail", json.dumps(rows))

    def test_latency_times_authorization_and_excludes_audit_fetch(self):
        clock = Mock(side_effect=[n for _ in range(20) for n in (1.0, 1.12)])
        with patch.object(live, "evaluate", return_value=permit()), \
                patch.object(live, "_check_audit", return_value=None):
            rows = live.authorization_samples("http://engine", ["signed.jwt"], {}, clock=clock)
        self.assertTrue(all(row["passed"] for row in rows))
        for row in rows:
            self.assertAlmostEqual(row["latency_ms"], 120)
        self.assertEqual(clock.call_count, 40)

    def test_five_seconds_is_a_strict_limit_and_failed_verification_cannot_improve_average(self):
        binding = {"po_ref": "P1", "line_id": 1, "bill_id": 1}
        for latency, success, expected in ((4999, True, "PASS"), (5000, True, "FAIL"), (1, False, "FAIL")):
            with self.subTest(latency=latency, success=success), TemporaryDirectory() as temp:
                records = {}
                rows = [{"latency_ms": latency, "passed": success} for _ in range(20)]
                with patch.object(live, "new_case", return_value=(binding, {}, ["root"], {})), \
                        patch.object(live, "register_chain"), \
                        patch.object(live, "authorization_samples", return_value=rows):
                    live.performance(None, {"audiences": []}, Path(temp), lambda key, metric, rows: records.update({key: metric}))
                self.assertEqual(records["latency_odoo"]["status"], expected)
                self.assertEqual(records["latency_brenner"]["status"], expected)

    def test_integration_rejects_tampered_export_and_preserves_all_hundred_attempts(self):
        binding = {"namespace": "integration", "po_ref": "P1", "line_id": 1, "bill_id": 1}
        proposal = {"unit_price": "52.45", "product_ref": "SUB"}
        backend = Mock()
        backend.snapshot.return_value = {"po_unit_price": "52.45", "product_ref": "SUB"}
        backend.perform.side_effect = [ActionResult("PERMIT", decision_id=f"decision-{n}",
                                                   audit_record_id=f"audit-{n}", outcome="committed") for n in range(100)]

        def export(binding, actions):
            decisions = [dict(action) for action in actions]
            for record in decisions[:6]:
                record["outcome"] = "denied"
            return {"decisions": decisions}

        backend.export_evidence.side_effect = export
        with TemporaryDirectory() as temp, redirect_stdout(io.StringIO()), \
                patch.object(live, "new_case", return_value=(binding, proposal, ["root", "child"], {})), \
                patch.object(live, "register_chain"), patch.object(live, "_check_audit", return_value=None):
            metric, rows = live.integration(backend, {"audiences": []}, Path(temp))
        self.assertEqual(metric["status"], "FAIL")
        self.assertEqual(sum(row["passed"] for row in rows), 94)
        self.assertEqual(backend.perform.call_count, 100)
        keys = [call.args[-1] for call in backend.perform.call_args_list]
        self.assertEqual(len(set(keys)), 100)

    def test_positive_control_prevents_deny_only_engine_from_passing_attacks(self):
        binding = {"po_ref": "P1", "line_id": 1, "bill_id": 1, "root": "root"}
        with TemporaryDirectory() as temp, patch.object(live, "new_case", return_value=(binding, {}, ["root"], {})), \
                patch.object(live, "register_chain"), patch.object(live, "evaluate", return_value=AuthorizationResult(False)), \
                self.assertRaises(IntegrationError):
            live.attacks(None, {"audiences": []}, Path(temp))
