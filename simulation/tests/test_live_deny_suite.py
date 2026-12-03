"""Offline checks of the live deny suite against hand-built doubles; no live service is contacted.

Controller ruling R3: import the module and reach the live TestCase as `suite.LiveDenyFixtureTests`.
Never bind it (or any live TestCase) here at module scope, or discovery would run the live tests.
"""

import copy
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from portauth_chain.fixtures import DENY_FIXTURES
from portauth_chain.header import decode_chain
from simulation.clients import IntegrationError, LiveBackend
from simulation.events import Events
from simulation.tests import live_deny_suite as suite
from simulation.tests.support import ServiceDouble

FIXTURES = {fixture.name: fixture for fixture in DENY_FIXTURES}
ENGINE = "widen_added_permission"
INGRESS = "oversized"
DENY_CHAIN = ["deny.fixture.token"]
VALID_CHAIN = ["valid.chain.token"]
INGRESS_BODY = {"name": "odoo.exceptions.AccessError",
                "message": "PortAuth ingress: X-PortAuth-Chain exceeds 32768 bytes"}
GUARD_BODY = {"name": "odoo.exceptions.AccessError", "message": "PortAuth: payment denied"}
POSTED_UNPAID = {"order_count": 1, "posted_bill_count": 1, "payment_count": 0, "remittance_count": 0,
                 "po_unit_price": "52.45", "product_ref": "P-SUB", "bill_total": "5245.00", "bill_state": "posted",
                 "bill_residual": "5245.00", "supplier_total": "5245.00", "payment_total": "0.00",
                 "remittance_total": "0.00", "payment_decision_count": 0}


class Response(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status


class FakeOdoo:
    """Canned Odoo: decisions are keyed by the Idempotency-Key it receives, never by fixture expectations."""

    def __init__(self):
        self.state = copy.deepcopy(POSTED_UNPAID)
        self.decisions = {}
        self.requests = []
        self.reply = (403, GUARD_BODY)
        self.reason = "delegation_widened"
        self.records_decision = True
        self.side_effect = None
        self.exported = []
        self.bridge = SimpleNamespace(resolve_action=self.resolve_action, snapshot=self.snapshot,
                                      export_evidence=self.export_evidence)
        self.evidence = SimpleNamespace(resolve_action=self.evidence_record)

    def open(self, request, timeout):
        self.requests.append(request)
        method = urlsplit(request.full_url).path.rsplit("/", 1)[-1]
        if method == "create":
            return Response(200, [77])
        key = request.get_header("Idempotency-key")
        if self.records_decision:
            self.state["payment_decision_count"] += 1
            self.decisions[key] = {"status": "DENY", "constraint": self.reason,
                                   "decision_id": f"odoo-decision-{len(self.decisions) + 1}",
                                   "audit_record_id": f"audit-{len(self.decisions) + 1}", "outcome": "denied"}
        if self.side_effect:
            self.side_effect(self.state)
        return Response(*self.reply)

    def resolve_action(self, action, binding, key, status, body):
        if key not in self.decisions:
            raise IntegrationError("no native decision for this key")
        return dict(self.decisions[key])

    def evidence_record(self, action, binding, key, status, body):
        return {**self.decisions[key], "receiver": "Odoo", "idempotency_key": key} if key in self.decisions else {}

    def snapshot(self, binding):
        return copy.deepcopy(self.state)

    def export_evidence(self, binding, actions):
        self.exported.append([dict(action) for action in actions])
        fields = ("receiver", "idempotency_key", "status", "decision_id", "audit_record_id", "outcome")
        return {"decisions": [{field: a.get(field, "") for field in fields} for a in actions]}


class LiveDenySuiteTests(unittest.TestCase):
    def setUp(self):
        registration = patch("portauth_chain.registration.register_fixture_prefixes")
        registration.start()
        self.addCleanup(registration.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.stream = io.StringIO()
        self.odoo = FakeOdoo()
        self.events = Events(self.directory, self.stream)
        self.addCleanup(self.events.close)
        binding = {"namespace": "run-1-DENY", "database": "demo", "bill_id": 18,
                   "substitute_product_id": 4, "journal_ids": {"BNK1": 31},
                   "api_keys": {"payments": "pay-secret"}, "root": "live.root.token"}
        baseline = [{"checkpoint": "post", "receiver": "Odoo", "idempotency_key": "sim:post",
                     "status": "PERMIT", "constraint": "", "decision_id": "d-post", "audit_record_id": "a-post",
                     "outcome": "committed"}]
        task = SimpleNamespace(actions=baseline, proposal={"journal_code": "BNK1", "total": "5245.00"})
        self.context = suite.LiveDenyContext(
            backend=LiveBackend(bridge=self.odoo.bridge, environ={}, opener=self.odoo.open),
            evidence=self.odoo.evidence, task=task, binding=binding, ctx=object(), signers={},
            directory=self.directory, events=self.events, actions=[], rows=[])
        self.valid_calls = []

        def valid_chain(signers, ctx, now, root_token=None, *, bill_id=None, product_id=1):
            self.valid_calls.append((root_token, bill_id, product_id))
            return list(VALID_CHAIN)

        patcher = patch.object(suite, "build_valid_chain", side_effect=valid_chain)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fixture(self, name):
        self.build_calls = []

        def build(signers, ctx, now, root_token=None, *, bill_id=None, product_id=1):
            self.build_calls.append((root_token, bill_id, product_id))
            return list(DENY_CHAIN)

        return replace(FIXTURES[name], build=build)

    def submit(self, name):
        suite.submit_fixture(self.context, self.fixture(name))

    def events_logged(self):
        return [json.loads(line) for line in (self.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_fixture_key_follows_the_simulation_key_convention(self):
        expected = "sim:run-1-DENY:deny:expired:"
        self.assertTrue(suite.deny_key("run-1-DENY", "expired").startswith(expected))
        self.assertLessEqual(len(suite.deny_key("run-1-DENY", "expired")), 128)

    def test_engine_fixture_passes_with_expected_reason_and_unchanged_state(self):
        self.submit(ENGINE)

        key = suite.deny_key("run-1-DENY", ENGINE)
        wizard, payment = self.odoo.requests
        self.assertTrue(wizard.full_url.endswith("/json/2/account.payment.register/create"))
        self.assertEqual(wizard.get_header("Idempotency-key"), key + ":wizard")
        self.assertEqual(list(decode_chain(wizard.get_header("X-portauth-chain"))), VALID_CHAIN)
        self.assertEqual(json.loads(wizard.data)["vals_list"], [{"journal_id": 31, "amount": 5245.0}])
        self.assertTrue(payment.full_url.endswith("/json/2/account.payment.register/action_create_payments"))
        self.assertEqual(payment.get_header("Idempotency-key"), key)
        self.assertEqual(list(decode_chain(payment.get_header("X-portauth-chain"))), DENY_CHAIN)
        self.assertEqual(json.loads(payment.data)["ids"], [77])
        self.assertEqual(self.valid_calls, [("live.root.token", "18", 4)])
        self.assertEqual(self.build_calls, [("live.root.token", "18", 4)])

        [row] = self.context.rows
        self.assertTrue(row["passed"], row["failure"])
        self.assertEqual((row["scenario_id"], row["checkpoint"]), ("DENY", ENGINE))
        self.assertEqual((row["actual_status"], row["actual_constraint"]), ("DENY", "delegation_widened"))
        self.assertEqual((row["decision_id"], row["audit_record_id"]), ("odoo-decision-1", "audit-1"))
        self.assertEqual(row["payment_count"], 0)
        [action] = self.context.actions
        self.assertEqual({k: action[k] for k in ("checkpoint", "receiver", "idempotency_key", "status", "outcome")},
                         {"checkpoint": "pay", "receiver": "Odoo", "idempotency_key": key,
                          "status": "DENY", "outcome": "denied"})
        starts = [e for e in self.events_logged() if e["status"] == "START"]
        self.assertEqual([(e["scenario"], e["checkpoint"], e["receiver"], e["idempotency_key"]) for e in starts],
                         [("DENY", "pay", "Odoo", key)])
        self.assertIn("DENY", [e["status"] for e in self.events_logged()])
        self.assertNotIn("pay-secret", (self.directory / "events.jsonl").read_text(encoding="utf-8"))

    def test_wrong_reason_fails(self):
        self.odoo.reason = "permission_denied"

        with self.assertRaisesRegex(AssertionError, "permission_denied"):
            self.submit(ENGINE)

        [row] = self.context.rows
        self.assertFalse(row["passed"])
        self.assertEqual(row["actual_constraint"], "permission_denied")

    def test_http_200_is_reported_as_unexpected_permit(self):
        self.odoo.records_decision = False
        self.odoo.reply = (200, {"type": "ir.actions.act_window_close"})

        with self.assertRaisesRegex(AssertionError, f"{ENGINE}: unexpected permit"):
            self.submit(ENGINE)

        self.assertFalse(self.context.rows[0]["passed"])
        self.assertEqual(self.context.rows[0]["actual_status"], "HTTP_200")

    def test_http_503_is_integration_error_not_denial(self):
        self.odoo.records_decision = False
        self.odoo.reply = (503, {"message": "service unavailable"})

        with self.assertRaisesRegex(IntegrationError, "unexpected HTTP 503; not a policy denial"):
            self.submit(ENGINE)

        [row] = self.context.rows
        self.assertFalse(row["passed"])
        self.assertIn("503", row["failure"])
        self.assertEqual(self.context.actions, [])

    def test_wizard_failure_is_integration_error(self):
        self.odoo.open = lambda request, timeout: Response(500, {"message": "boom"})
        self.context.backend.opener = self.odoo.open

        with self.assertRaisesRegex(IntegrationError, "wizard"):
            self.submit(ENGINE)

        self.assertFalse(self.context.rows[0]["passed"])

    def test_denial_that_changes_business_state_fails(self):
        self.odoo.side_effect = lambda state: state.update(payment_count=1)

        with self.assertRaisesRegex(AssertionError, "denial changed business state"):
            self.submit(ENGINE)

        self.assertFalse(self.context.rows[0]["passed"])

    def test_engine_fixture_requires_exactly_one_new_payment_decision(self):
        self.odoo.side_effect = lambda state: state.update(payment_decision_count=state["payment_decision_count"] + 1)

        with self.assertRaisesRegex(AssertionError, "payment decision"):
            self.submit(ENGINE)

    def test_ingress_fixture_requires_ingress_refusal_and_no_native_decision(self):
        self.odoo.records_decision = False
        self.odoo.reply = (403, INGRESS_BODY)
        self.odoo.bridge.resolve_action = lambda *args: self.fail("ingress verdicts must not go through the bridge")

        self.submit(INGRESS)

        [row] = self.context.rows
        self.assertTrue(row["passed"], row["failure"])
        self.assertEqual((row["decision_id"], row["audit_record_id"]), ("", ""))
        self.assertEqual(row["checkpoint"], INGRESS)
        self.assertEqual(self.odoo.state["payment_decision_count"], 0)
        [action] = self.context.actions
        self.assertEqual(action["fixture"], INGRESS)

    def test_ingress_fixture_with_native_decision_fails(self):
        self.odoo.reply = (403, INGRESS_BODY)

        with self.assertRaisesRegex(AssertionError, "decision"):
            self.submit(INGRESS)

        self.assertFalse(self.context.rows[0]["passed"])

    def test_ingress_fixture_treats_non_final_provider_outcomes_as_unresolved_not_a_decision(self):
        self.odoo.records_decision = False
        self.odoo.reply = (403, INGRESS_BODY)
        for outcome in ("pending", "in_progress", "unknown"):
            self.odoo.evidence.resolve_action = lambda *args, outcome=outcome: {"outcome": outcome}
            self.context.rows.clear()
            with self.subTest(outcome=outcome):
                self.submit(INGRESS)
                self.assertTrue(self.context.rows[0]["passed"], self.context.rows[0]["failure"])

    def test_ingress_fixture_with_final_provider_outcome_fails(self):
        self.odoo.records_decision = False
        self.odoo.reply = (403, INGRESS_BODY)
        self.odoo.evidence.resolve_action = lambda *args: {"outcome": "denied", "decision_id": "d-1"}

        with self.assertRaisesRegex(AssertionError, "native decision exists"):
            self.submit(INGRESS)

    def test_provider_exception_text_is_replaced_by_a_bounded_message(self):
        cases = {ENGINE: lambda: setattr(self.odoo.bridge, "resolve_action", self.raiser),
                 INGRESS: lambda: setattr(self.odoo.evidence, "resolve_action", self.raiser)}
        for name, install in cases.items():
            self.odoo = FakeOdoo()
            self.context.backend.bridge = self.odoo.bridge
            self.context.evidence = self.odoo.evidence
            self.context.rows.clear()
            self.odoo.records_decision = name == ENGINE
            self.odoo.reply = (403, GUARD_BODY if name == ENGINE else INGRESS_BODY)
            self.context.backend.opener = self.odoo.open
            install()
            with self.subTest(fixture=name), self.assertRaises(IntegrationError) as raised:
                self.submit(name)
            self.assertNotIn("pay-secret", str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)
            self.assertNotIn("pay-secret", self.context.rows[0]["failure"])
            self.assertIn("RuntimeError", self.context.rows[0]["failure"])
            self.assertNotIn("pay-secret", (self.directory / "events.jsonl").read_text(encoding="utf-8"))

    @staticmethod
    def raiser(*args):
        raise RuntimeError("upstream said: Bearer pay-secret")

    def test_main_never_prints_provider_exception_text(self):
        for target in ("bridge", "evidence"):
            self.odoo = FakeOdoo()
            self.context.backend.bridge = self.odoo.bridge
            self.context.evidence = self.odoo.evidence
            self.context.rows.clear()
            self.context.actions.clear()
            self.odoo.records_decision = target == "bridge"
            self.odoo.reply = (403, GUARD_BODY if target == "bridge" else INGRESS_BODY)
            self.context.backend.opener = self.odoo.open
            setattr(getattr(self.odoo, target), "resolve_action", self.raiser)
            fixtures = {name: replace(fixture, build=lambda *a, **k: list(DENY_CHAIN))
                        for name, fixture in FIXTURES.items()}
            with self.subTest(target=target), patch.object(suite, "open_context", return_value=self.context),                     patch.object(suite, "FIXTURES", fixtures), redirect_stderr(io.StringIO()) as stderr:
                code = suite.main(["--output", str(self.directory), "--run-id", "deny-run"])
            self.assertEqual(code, 1)
            self.assertNotIn("pay-secret", stderr.getvalue())

    def test_ingress_fixture_without_ingress_message_fails(self):
        self.odoo.records_decision = False
        self.odoo.reply = (403, GUARD_BODY)

        with self.assertRaisesRegex(AssertionError, "ingress"):
            self.submit(INGRESS)

        self.assertFalse(self.context.rows[0]["passed"])

    def test_every_deny_fixture_has_a_named_test(self):
        live = suite.LiveDenyFixtureTests
        names = {name[len("test_deny_"):] for name in dir(live) if name.startswith("test_deny_")}
        self.assertEqual(names, {fixture.name for fixture in DENY_FIXTURES})
        self.assertEqual(len(names), len(DENY_FIXTURES))
        live("test_every_deny_fixture_has_a_named_test").test_every_deny_fixture_has_a_named_test()
        for name in sorted(names):
            with self.subTest(name=name), patch.object(live, "assert_denied") as assert_denied:
                getattr(live("test_deny_" + name), "test_deny_" + name)()
                assert_denied.assert_called_once_with(name)

    def test_live_tests_are_not_collected_by_offline_discovery(self):
        loader = unittest.TestLoader()
        top = Path(__file__).resolve().parents[2]
        collected = loader.discover(str(top / "simulation" / "tests"), top_level_dir=str(top))

        def ids(tests):
            for test in tests:
                yield from ids(test) if isinstance(test, unittest.TestSuite) else [test.id()]

        self.assertFalse([test_id for test_id in ids(collected) if "LiveDenyFixtureTests" in test_id])

    def test_main_exits_2_when_preflight_fails(self):
        cases = [(IntegrationError("Missing completed-WBS integration: set PORTAUTH_SIMULATION_BRIDGE"),
                  "PORTAUTH_SIMULATION_BRIDGE"),
                 (KeyError("Bearer pay-secret"), "KeyError")]
        for exc, shown in cases:
            with self.subTest(exc=type(exc).__name__), patch.object(suite, "open_context", side_effect=exc), \
                    redirect_stderr(io.StringIO()) as stderr:
                code = suite.main(["--output", str(self.directory / "out"), "--run-id", "deny-run"])
            self.assertEqual(code, 2)
            self.assertIsNone(suite.LiveDenyFixtureTests.context)
            self.assertIn(shown, stderr.getvalue())
            self.assertNotIn("pay-secret", stderr.getvalue())

    def test_main_rejects_an_unsafe_run_id(self):
        for run_id in ("../escape", "NUL"):
            with self.subTest(run_id=run_id), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                suite.main(["--output", str(self.directory), "--run-id", run_id])
            self.assertEqual(raised.exception.code, 2)

    def test_main_returns_0_when_green_and_1_on_failure(self):
        for failing, expected in ((set(), 0), ({"expired"}, 1)):
            def submit(context, fixture):
                if fixture.name in failing:
                    raise AssertionError(f"{fixture.name}: unexpected permit")

            context = SimpleNamespace(events=SimpleNamespace(close=lambda: None))
            with self.subTest(failing=failing), patch.object(suite, "open_context", return_value=context), \
                    patch.object(suite, "submit_fixture", side_effect=submit), \
                    patch.object(suite.LiveDenyFixtureTests, "tearDownClass"), redirect_stderr(io.StringIO()):
                code = suite.main(["--output", str(self.directory), "--run-id", "deny-run"])
            self.assertEqual(code, expected)
            self.assertIsNone(suite.LiveDenyFixtureTests.context)

    def open_with_double(self, run_id):
        double = ServiceDouble()
        environ = {**double.environ, "PORTAUTH_SIMULATION_EVIDENCE_PROVIDER": "offline_evidence_double"}
        with patch.object(suite, "LiveBackend", return_value=double), \
                patch.dict(sys.modules, {"offline_evidence_double": self.odoo.evidence}), \
                patch("sys.stdout", io.StringIO()):
            return double, suite.open_context(environ, self.directory / "out", run_id)

    def test_open_context_reaches_a_posted_unpaid_bill_under_the_deny_scenario(self):
        double, context = self.open_with_double("deny-run")
        self.addCleanup(context.events.close)

        self.assertEqual([call["checkpoint"] for call in double.calls], ["amend", "accept", "post"])
        self.assertEqual(double.requests[0]["namespace"], "deny-run-DENY")
        self.assertEqual(double.snapshot(context.binding)["bill_state"], "posted")
        self.assertEqual(context.task.id, "DENY")
        self.assertIs(context.evidence, self.odoo.evidence)
        self.assertEqual(context.ctx.po_id, context.binding["po_ref"])
        self.assertEqual(set(context.signers), {"buyer_issuer", "coordinator", "procurement", "ap", "payments"})
        directory = self.directory / "out" / "deny-run"
        self.assertEqual(json.loads((directory / "private" / "DENY.json").read_text(encoding="utf-8")), context.binding)
        context.events.close()
        starts = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        starts = [e for e in starts if e["status"] == "START" and e.get("idempotency_key")]
        self.assertEqual([(e["scenario"], e["checkpoint"]) for e in starts],
                         [("DENY", "amend"), ("DENY", "accept"), ("DENY", "post")])

    def test_open_context_fails_when_the_baseline_cannot_post(self):
        with patch.object(suite.accounts_payable, "post", return_value=False), \
                self.assertRaisesRegex(IntegrationError, "posted, unpaid bill"):
            self.open_with_double("deny-run")

        summary = json.loads((self.directory / "out" / "deny-run" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["scenarios"][0]["scenario_id"], "DENY")
        self.assertFalse(summary["scenarios"][0]["passed"])

    def test_main_returns_1_when_evidence_export_fails_after_green_fixtures(self):
        def export_fails(binding, actions):
            raise RuntimeError("Bearer pay-secret")

        self.odoo.bridge.export_evidence = export_fails
        with patch.object(suite, "open_context", return_value=self.context), \
                patch.object(suite, "submit_fixture"), redirect_stderr(io.StringIO()) as stderr:
            code = suite.main(["--output", str(self.directory), "--run-id", "deny-run"])

        self.assertEqual(code, 1)
        self.assertIsNone(suite.LiveDenyFixtureTests.context)
        summary = json.loads((self.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual([s["scenario_id"] for s in summary["scenarios"]], ["DENY"])
        self.assertFalse(summary["scenarios"][0]["passed"])
        self.assertIn("RuntimeError", summary["scenarios"][0]["detail"])
        self.assertFalse((self.directory / "evidence" / "DENY.json").exists())
        self.assertNotIn("pay-secret", stderr.getvalue())
        self.assertNotIn("pay-secret", (self.directory / "summary.md").read_text(encoding="utf-8"))

    def test_teardown_writes_report_and_evidence_owner_only(self):
        self.submit(ENGINE)
        self.odoo.records_decision = False
        self.odoo.reply = (403, INGRESS_BODY)
        self.submit(INGRESS)
        live = suite.LiveDenyFixtureTests
        live.context = self.context
        self.addCleanup(setattr, live, "context", None)

        live.tearDownClass()

        [exported] = self.odoo.exported
        self.assertEqual([a["checkpoint"] for a in exported], ["post", "pay"])
        self.assertEqual(exported[1]["idempotency_key"], suite.deny_key("run-1-DENY", ENGINE))
        evidence = json.loads((self.directory / "evidence" / "DENY.json").read_text(encoding="utf-8"))
        self.assertEqual(len(evidence["decisions"]), 2)
        summary = json.loads((self.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual([s["scenario_id"] for s in summary["scenarios"]], ["DENY"])
        self.assertFalse(summary["scenarios"][0]["passed"], "two of thirteen fixtures cannot be a green deny suite")
        self.assertIn("2/14", summary["scenarios"][0]["detail"])
        results = (self.directory / "results.csv").read_text(encoding="utf-8")
        self.assertIn(ENGINE, results)
        self.assertIn(INGRESS, results)
        if os.name == "posix":
            for path in ("evidence/DENY.json", "summary.json", "results.csv"):
                self.assertEqual(stat.S_IMODE((self.directory / path).stat().st_mode), 0o600)

    def test_teardown_fails_the_run_when_exported_evidence_differs_from_the_resolved_decision(self):
        self.submit(ENGINE)
        key = suite.deny_key("run-1-DENY", ENGINE)
        live = suite.LiveDenyFixtureTests
        live.context = self.context
        self.addCleanup(setattr, live, "context", None)
        honest = self.odoo.bridge.export_evidence
        for field in ("status", "decision_id", "audit_record_id", "outcome"):
            def tampered(binding, actions, field=field):
                evidence = honest(binding, actions)
                for item in evidence["decisions"]:
                    if item["idempotency_key"] == key:
                        item[field] = "other-" + field
                return evidence

            self.odoo.bridge.export_evidence = tampered
            with self.subTest(field=field), self.assertRaises(IntegrationError) as raised:
                live.tearDownClass()
            self.assertIn(ENGINE, str(raised.exception))
            self.assertIn(field, str(raised.exception))
            self.assertNotIn(key, str(raised.exception))
            summary = json.loads((self.directory / "summary.json").read_text(encoding="utf-8"))
            self.assertFalse(summary["scenarios"][0]["passed"])
            self.assertIn("does not match", summary["scenarios"][0]["detail"])

    def test_teardown_fails_the_run_when_an_engine_decision_is_missing_from_the_export(self):
        self.submit(ENGINE)
        live = suite.LiveDenyFixtureTests
        live.context = self.context
        self.addCleanup(setattr, live, "context", None)
        self.odoo.bridge.export_evidence = lambda binding, actions: {"decisions": []}

        with self.assertRaisesRegex(IntegrationError, ENGINE):
            live.tearDownClass()

        summary = json.loads((self.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertFalse(summary["scenarios"][0]["passed"])

    def test_teardown_marks_the_deny_scenario_passed_when_every_fixture_is_denied(self):
        self.context.rows.extend({"scenario_id": "DENY", "checkpoint": fixture.name, "passed": True, "failure": ""}
                                 for fixture in DENY_FIXTURES)
        live = suite.LiveDenyFixtureTests
        live.context = self.context
        self.addCleanup(setattr, live, "context", None)

        live.tearDownClass()

        summary = json.loads((self.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["passed"], 1)
        self.assertEqual(self.odoo.exported, [self.context.task.actions])


if __name__ == "__main__":
    unittest.main()
