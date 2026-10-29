import io
import json
import os
import stat
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from simulation.clients import IntegrationError, LiveBackend
from simulation.events import Events
from simulation.run import main
from simulation.tests.support import ServiceDouble
from simulation.tests.provider_support import install_bill_profile_double


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        install_bill_profile_double(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.stream = io.StringIO()

    def run_case(self, backend, *arguments):
        code = main(["--output", str(self.output), "--run-id", "contract", *arguments],
                    backend=backend, environ=getattr(backend, "environ", {}), stream=self.stream)
        return code, self.output / "contract"

    def test_all_eight_scenarios(self):
        backend = ServiceDouble()
        code, directory = self.run_case(backend, "--suite", "full")
        self.assertEqual(code, 0, self.stream.getvalue())
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["passed"], 8)
        self.assertEqual(len(backend.bindings), 8)
        self.assertTrue((directory / "results.csv").exists())
        self.assertEqual(len(list((directory / "evidence").glob("*.json"))), 8)
        self.assertIn("S08", self.stream.getvalue())
        self.assertNotIn("eyJ", self.stream.getvalue())
        self.assertNotIn("test-only-procurement", (directory / "events.jsonl").read_text(encoding="utf-8"))
        private_files = list((directory / "private").glob("*.json"))
        self.assertEqual(len(private_files), 8)
        for path in private_files:
            self.assertIn("root", json.loads(path.read_text(encoding="utf-8")))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        # Windows inherits NTFS ACLs; chmod does not implement Unix owner bits.
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE((directory / "private").stat().st_mode), 0o700)
        self.assertTrue(all("expectations" not in request for request in backend.requests))

    def test_both_receivers_see_same_bytes_after_buyer_denial(self):
        backend = ServiceDouble()
        code, _ = self.run_case(backend, "--scenario", "S02")
        self.assertEqual(code, 0, self.stream.getvalue())
        self.assertEqual([c["checkpoint"] for c in backend.calls], ["amend", "accept"])
        self.assertEqual(backend.calls[0]["chain"], backend.calls[1]["chain"])
        self.assertIn("Accounts Payable and Payments will not run", self.stream.getvalue())

    def test_wrong_journal_stops_remittance_and_leaves_bill_unpaid(self):
        backend = ServiceDouble()
        code, _ = self.run_case(backend, "--scenario", "S04")
        self.assertEqual(code, 0, self.stream.getvalue())
        state = next(iter(backend.states.values()))
        self.assertEqual(state["posted_bill_count"], 1)
        self.assertEqual(state["payment_count"], 0)
        self.assertEqual(state["bill_residual"], "5245.00")
        self.assertNotIn("remit", [c["checkpoint"] for c in backend.calls])

    def test_repeat_reuses_exact_chain_and_key_without_second_payment(self):
        backend = ServiceDouble()
        code, _ = self.run_case(backend, "--scenario", "S08")
        self.assertEqual(code, 0, self.stream.getvalue())
        calls = [c for c in backend.calls if c["checkpoint"] in {"pay", "pay_repeat"}]
        self.assertEqual(calls[0]["chain"], calls[1]["chain"])
        self.assertEqual(calls[0]["key"], calls[1]["key"])
        self.assertEqual(next(iter(backend.states.values()))["payment_decision_count"], 1)

    def test_missing_native_evidence_never_passes(self):
        class NoEvidence(ServiceDouble):
            def export_evidence(self, *_):
                return {"decisions": []}
        code, directory = self.run_case(NoEvidence(), "--scenario", "S01")
        self.assertEqual(code, 1)
        self.assertIn("exactly one native logical decision", (directory / "results.csv").read_text(encoding="utf-8"))

    def test_permit_with_rollback_stops_downstream_tasks(self):
        class Rollback(ServiceDouble):
            def perform(self, *args):
                return replace(super().perform(*args), outcome="rolled_back")
        backend = Rollback()
        code, directory = self.run_case(backend, "--scenario", "S01")
        self.assertEqual(code, 1)
        self.assertEqual([c["checkpoint"] for c in backend.calls], ["amend"])
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
        self.assertFalse(any(e["status"] == "PERMIT" for e in events))

    def test_denial_with_business_write_is_failure(self):
        class BadGuard(ServiceDouble):
            def perform(self, *args):
                result = super().perform(*args)
                if result.status == "DENY":
                    next(iter(self.states.values()))["po_unit_price"] = "99.00"
                return result
        code, _ = self.run_case(BadGuard(), "--scenario", "S02")
        self.assertEqual(code, 1)
        self.assertIn("denied action changed business state", self.stream.getvalue())

    def test_success_without_persisted_write_stops_handoff(self):
        class NoWrite(ServiceDouble):
            def perform(self, *args):
                result = super().perform(*args)
                next(iter(self.states.values()))["po_unit_price"] = "50.00"
                return result
        backend = NoWrite()
        code, _ = self.run_case(backend, "--scenario", "S01")
        self.assertEqual(code, 1)
        self.assertEqual(len(backend.calls), 1)

    def test_service_error_is_not_expected_denial(self):
        class Outage(ServiceDouble):
            def perform(self, *_):
                raise IntegrationError("unexpected HTTP 500")
        code, _ = self.run_case(Outage(), "--scenario", "S02")
        self.assertEqual(code, 1)

    def test_start_is_flushed_before_service_call(self):
        stream = self.stream
        class Observed(ServiceDouble):
            def perform(self, *args):
                self.start_visible = "START" in stream.getvalue() and "Procurement asks to change Caldwell's order" in stream.getvalue()
                return super().perform(*args)
        backend = Observed()
        code, _ = self.run_case(backend, "--scenario", "S01")
        self.assertEqual(code, 0)
        self.assertTrue(backend.start_visible)

    def test_slow_service_emits_wait_while_action_is_in_flight(self):
        observed_wait = threading.Event()
        emit = Events.emit

        def observe(events, scenario, role, status, message, **fields):
            emit(events, scenario, role, status, message, **fields)
            if status == "WAIT":
                observed_wait.set()

        class Slow(ServiceDouble):
            delayed = False
            def perform(self, *args):
                if not self.delayed:
                    self.delayed = True
                    if not observed_wait.wait(timeout=10):
                        raise AssertionError("WAIT was not emitted while the request was in flight")
                return super().perform(*args)
        with patch.object(Events, "emit", observe):
            code, directory = self.run_case(Slow(), "--scenario", "S01")
        self.assertEqual(code, 0)
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        statuses = [e["status"] for e in events if e.get("checkpoint") == "amend"]
        self.assertEqual(statuses[0], "START")
        self.assertEqual(statuses[-1], "PERMIT")
        self.assertGreaterEqual(len(statuses[1:-1]), 1)
        self.assertTrue(all(status == "WAIT" for status in statuses[1:-1]))

    def test_second_business_payment_fails_even_with_one_native_decision(self):
        class DuplicatePayment(ServiceDouble):
            def perform(self, *args):
                result = super().perform(*args)
                if args[0] == "pay_repeat":
                    next(iter(self.states.values()))["payment_count"] = 2
                return result
        code, _ = self.run_case(DuplicatePayment(), "--scenario", "S08")
        self.assertEqual(code, 1)
        self.assertIn("persisted business state", self.stream.getvalue())

    def test_repeat_with_new_native_identity_stops_before_remittance(self):
        class ChangedIdentity(ServiceDouble):
            def perform(self, *args):
                result = super().perform(*args)
                return replace(result, audit_record_id="different-engine-audit") if args[0] == "pay_repeat" else result
        backend = ChangedIdentity()
        code, _ = self.run_case(backend, "--scenario", "S08")
        self.assertEqual(code, 1)
        self.assertNotIn("remit", [c["checkpoint"] for c in backend.calls])
        self.assertIn("changed native decision identity", self.stream.getvalue())

    def test_repeat_with_extra_logical_decision_stops_before_remittance(self):
        class ExtraDecision(ServiceDouble):
            def perform(self, *args):
                result = super().perform(*args)
                if args[0] == "pay_repeat":
                    next(iter(self.states.values()))["payment_decision_count"] = 2
                return result
        backend = ExtraDecision()
        code, _ = self.run_case(backend, "--scenario", "S08")
        self.assertEqual(code, 1)
        self.assertNotIn("remit", [c["checkpoint"] for c in backend.calls])

    def test_missing_bridge_exits_before_creating_company_records(self):
        code, directory = self.run_case(LiveBackend(environ={}), "--scenario", "S01")
        self.assertEqual(code, 2)
        self.assertIn("No company records were created", self.stream.getvalue())
        self.assertFalse((directory / "private").exists())

    def test_existing_namespace_is_not_reseeded(self):
        (self.output / "contract").mkdir()
        backend = ServiceDouble()
        code, _ = self.run_case(backend, "--scenario", "S01")
        self.assertEqual(code, 2)
        self.assertEqual(backend.requests, [])

    def test_root_with_wrong_record_binding_rejected_before_tasks(self):
        class WrongBinding(ServiceDouble):
            def prepare(self, request):
                result = super().prepare(request)
                result["line_id"] += 900
                return result
        backend = WrongBinding()
        code, _ = self.run_case(backend, "--scenario", "S01")
        self.assertEqual(code, 1)
        self.assertEqual(backend.calls, [])

    def test_unknown_scenario_does_not_create_namespace(self):
        code, directory = self.run_case(ServiceDouble(), "--scenario", "S99")
        self.assertEqual(code, 2)
        self.assertFalse(directory.exists())

    def test_watch_shutdown_keeps_success_exit_code_and_closes_log(self):
        backend = ServiceDouble()
        with patch("simulation.watch.wait_for_interrupt", side_effect=KeyboardInterrupt):
            code, directory = self.run_case(backend, "--scenario", "S01", "--watch", "--port", "0")
        self.assertEqual(code, 0, self.stream.getvalue())
        # Windows cannot rename an open event log: this also checks shutdown ordering.
        source = directory / "events.jsonl"
        renamed = source.with_name("closed-events.jsonl")
        source.rename(renamed)
        self.assertTrue(renamed.is_file())
