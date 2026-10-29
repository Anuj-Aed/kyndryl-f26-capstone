import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from scripts.verify_live_run import main, verify_run

ADMIN_KEY = "admin-key-SECRET-123"
ENV = {
    "PORTAUTH_ENGINE_URL": "http://engine.test:3200",
    "PORTAUTH_BRENNER_ENGINE_URL": "http://brenner-engine.test:3400",
    "PORTAUTH_ODOO_URL": "http://odoo.test:8069",
    "PORTAUTH_FINANCE_ADMIN_KEY": ADMIN_KEY,
}
CHAIN_SECRET = "eyJhbGciOiJFZERTQSJ9.CHAINSECRET.sig"


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._raw = json.dumps(body).encode()

    def read(self, limit=-1):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeServices:
    """Serves canned JSON per URL path and records every request."""

    def __init__(self):
        self.audits = {}
        self.bills = {}
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        parts = urlsplit(request.full_url)
        if parts.path.startswith("/audit/verify/"):
            key = (parts.netloc, parts.path.rsplit("/", 1)[1])
            replies = self.audits.get(key, (200, {"verified": False, "error": "Audit record not found"}))
            if isinstance(replies, list):
                replies = replies.pop(0) if len(replies) > 1 else replies[0]
            return FakeResponse(*replies)
        if parts.path == "/json/2/account.move/read":
            ids = json.loads(request.data)["ids"]
            bill = self.bills.get((request.get_header("X-odoo-database"), ids[0]))
            return FakeResponse(200, [bill]) if bill else FakeResponse(404, {"message": "missing"})
        return FakeResponse(404, {"error": "not_found"})

    def audit_urls(self):
        return [r.full_url for r in self.requests if "/audit/verify/" in r.full_url]


def signed(decision):
    return (200, {"verified": True, "signedFields": {"decision": decision, "errorCode": None}})


def decision(receiver, key, status, outcome, audit, constraint=""):
    return {"receiver": receiver, "idempotency_key": key, "status": status, "constraint": constraint,
            "decision_id": "d-" + audit, "audit_record_id": audit, "outcome": outcome}


def start(scenario, checkpoint, receiver, key):
    return {"sequence": 1, "scenario": scenario, "role": "agent", "status": "START", "message": "m",
            "checkpoint": checkpoint, "receiver": receiver, "idempotency_key": key}


class RunFixture:
    def __init__(self, root):
        self.directory = Path(root) / "run"
        for name in ("private", "evidence"):
            (self.directory / name).mkdir(parents=True)
        self.events = []
        self.services = FakeServices()
        self.counts = (1, 1)
        self.scenario_ids = []

    def summary(self, passed, total):
        self.counts = (passed, total)
        self.write_summary()

    def write_summary(self):
        passed, total = self.counts
        (self.directory / "summary.json").write_text(json.dumps(
            {"passed": passed, "total": total,
             "scenarios": [{"scenario_id": name, "passed": passed == total, "detail": "d"} for name in self.scenario_ids]}))

    def scenario(self, scenario_id, decisions, checkpoints, bill, binding_extra=None):
        self.scenario_ids.append(scenario_id)
        for item, (checkpoint, receiver) in zip(decisions, checkpoints):
            self.events.append(start(scenario_id, checkpoint, receiver, item["idempotency_key"]))
        (self.directory / "evidence" / f"{scenario_id}.json").write_text(
            json.dumps({"native": {"chain": CHAIN_SECRET}, "decisions": decisions}))
        binding = {"bill_id": 41, "database": "db_" + scenario_id, "namespace": "run-" + scenario_id,
                   "root": CHAIN_SECRET, **(binding_extra or {})}
        (self.directory / "private" / f"{scenario_id}.json").write_text(json.dumps(binding))
        if bill is not None:
            self.services.bills[("db_" + scenario_id, 41)] = bill
        for item in decisions:
            engine = "brenner-engine.test:3400" if item["receiver"] == "Brenner" else "engine.test:3200"
            expected = "allow" if item["status"] == "PERMIT" else "deny"
            self.services.audits[(engine, item["audit_record_id"])] = signed(expected)

    def finish(self):
        self.write_summary()
        (self.directory / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.events))
        return self.directory


def happy_run(root, bill=None):
    run = RunFixture(root)
    run.summary(1, 1)
    run.scenario("S1", [
        decision("Odoo", "sim:post", "PERMIT", "committed", "a-post"),
        decision("Odoo", "sim:pay", "PERMIT", "committed", "a-pay"),
        decision("Brenner", "sim:remit", "PERMIT", "committed", "a-remit"),
    ], [("post", "Odoo"), ("pay", "Odoo"), ("remit", "Brenner")],
        bill or {"state": "posted", "amount_total": 5245.0, "amount_residual": 0.0})
    return run


class VerifyLiveRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def verify(self, run, sleeps=None):
        directory = run.finish()
        sleeper = sleeps.append if sleeps is not None else (lambda seconds: None)
        return verify_run(directory, environ=ENV, opener=run.services, sleeper=sleeper)

    def test_verified_permit_and_paid_bill_pass(self):
        run = happy_run(self.root)
        self.assertEqual(self.verify(run), [])

    def test_unsigned_audit_record_is_retried_then_fails(self):
        run = happy_run(self.root)
        run.services.audits[("engine.test:3200", "a-post")] = (
            200, {"verified": False, "error": "Audit record not yet signed"})
        sleeps = []
        failures = self.verify(run, sleeps)
        self.assertEqual(sleeps, [0.5] * 4)
        self.assertEqual(len([u for u in run.services.audit_urls() if u.endswith("/a-post")]), 5)
        self.assertTrue(any("audit" in f for f in failures))

    def test_unsigned_record_that_signs_on_reread_passes(self):
        run = happy_run(self.root)
        run.services.audits[("engine.test:3200", "a-post")] = [
            (200, {"verified": False, "error": "Audit record not yet signed"}), signed("allow")]
        sleeps = []
        self.assertEqual(self.verify(run, sleeps), [])
        self.assertEqual(len(sleeps), 1)

    def test_missing_audit_record_fails(self):
        run = happy_run(self.root)
        run.services.audits[("engine.test:3200", "a-post")] = (404, {"error": "not_found"})
        failures = self.verify(run)
        self.assertTrue(any("S1 Odoo" in f and "audit" in f for f in failures))

    def test_unknown_audit_record_reported_as_unverified_fails(self):
        run = happy_run(self.root)
        del run.services.audits[("engine.test:3200", "a-post")]
        self.assertTrue(any("audit" in f for f in self.verify(run)))

    def test_decision_mismatch_fails(self):
        run = happy_run(self.root)
        run.services.audits[("engine.test:3200", "a-pay")] = signed("deny")
        failures = self.verify(run)
        self.assertTrue(any("S1 Odoo" in f and "audit" in f for f in failures))

    def test_empty_audit_record_id_fails(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [decision("Odoo", "sim:post", "PERMIT", "committed", "")],
                     [("post", "Odoo")], {"state": "posted", "amount_total": 10.0, "amount_residual": 10.0})
        failures = self.verify(run)
        self.assertTrue(any("audit" in f for f in failures))
        self.assertEqual(run.services.audit_urls(), [])

    def test_brenner_audit_is_checked_on_brenner_engine(self):
        run = happy_run(self.root)
        self.assertEqual(self.verify(run), [])
        brenner = [u for u in run.services.audit_urls() if u.endswith("/a-remit")]
        self.assertEqual(len(brenner), 1)
        self.assertEqual(urlsplit(brenner[0]).netloc, "brenner-engine.test:3400")
        odoo = [u for u in run.services.audit_urls() if u.endswith("/a-post")]
        self.assertEqual(urlsplit(odoo[0]).netloc, "engine.test:3200")

    def test_default_engine_ports_apply_when_unset(self):
        run = happy_run(self.root)
        run.services.audits = {("localhost:3200", "a-post"): signed("allow"), ("localhost:3200", "a-pay"): signed("allow"),
                               ("localhost:3400", "a-remit"): signed("allow")}
        directory = run.finish()
        env = {"PORTAUTH_ODOO_URL": ENV["PORTAUTH_ODOO_URL"], "PORTAUTH_FINANCE_ADMIN_KEY": ADMIN_KEY}
        self.assertEqual(verify_run(directory, environ=env, opener=run.services, sleeper=lambda s: None), [])

    def test_bill_read_uses_bearer_key_database_and_ids(self):
        run = happy_run(self.root)
        self.assertEqual(self.verify(run), [])
        read = [r for r in run.services.requests if r.full_url.endswith("/json/2/account.move/read")][0]
        self.assertEqual(read.get_header("Authorization"), "Bearer " + ADMIN_KEY)
        self.assertEqual(read.get_header("X-odoo-database"), "db_S1")
        self.assertEqual(json.loads(read.data), {"ids": [41], "fields": ["state", "amount_total", "amount_residual"]})

    def test_committed_payment_requires_zero_residual(self):
        run = happy_run(self.root, {"state": "posted", "amount_total": 5245.0, "amount_residual": 5245.0})
        failures = self.verify(run)
        self.assertTrue(any("S1 Odoo" in f and "state" in f for f in failures))

    def test_denied_payment_requires_unchanged_residual(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [
            decision("Odoo", "sim:post", "PERMIT", "committed", "a-post"),
            decision("Odoo", "sim:pay", "DENY", "denied", "a-pay", "amount"),
        ], [("post", "Odoo"), ("pay", "Odoo")], {"state": "posted", "amount_total": 5245.0, "amount_residual": 0.0})
        self.assertTrue(any("state" in f for f in self.verify(run)))

    def test_denied_payment_with_unpaid_posted_bill_passes(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [
            decision("Odoo", "sim:post", "PERMIT", "committed", "a-post"),
            decision("Odoo", "sim:pay", "DENY", "denied", "a-pay", "amount"),
        ], [("post", "Odoo"), ("pay", "Odoo")], {"state": "posted", "amount_total": "5245.00", "amount_residual": 5245.0})
        self.assertEqual(self.verify(run), [])

    def test_repeated_payment_with_same_key_counts_once_as_pay(self):
        run = happy_run(self.root)
        run.events.append(start("S1", "pay_repeat", "Odoo", "sim:pay"))
        self.assertEqual(self.verify(run), [])

    def test_deny_suite_with_many_uncommitted_payments_expects_posted_unpaid_bill(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        decisions = [decision("Odoo", f"sim:pay{i}", "DENY", "denied", f"a-{i}", "attenuation") for i in range(4)]
        decisions.append(decision("Odoo", "sim:post", "PERMIT", "committed", "a-post"))
        run.scenario("DENY", decisions, [("pay", "Odoo")] * 4 + [("post", "Odoo")],
                     {"state": "posted", "amount_total": 100.0, "amount_residual": 100.0})
        self.assertEqual(self.verify(run), [])
        run.services.bills[("db_DENY", 41)] = {"state": "posted", "amount_total": 100.0, "amount_residual": 0.0}
        self.assertTrue(any("DENY Odoo" in f and "state" in f for f in self.verify(run)))

    def test_nothing_committed_requires_draft_bill(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("DENY", [decision("Odoo", "sim:post", "DENY", "denied", "a-post", "x")], [("post", "Odoo")],
                     {"state": "draft", "amount_total": 100.0, "amount_residual": 100.0})
        self.assertEqual(self.verify(run), [])
        run.services.bills[("db_DENY", 41)] = {"state": "posted", "amount_total": 100.0, "amount_residual": 100.0}
        self.assertTrue(any("state" in f for f in self.verify(run)))

    def test_unreadable_bill_fails(self):
        run = happy_run(self.root)
        run.services.bills.clear()
        self.assertTrue(any("S1 Odoo" in f and "state" in f for f in self.verify(run)))

    def test_failed_summary_fails(self):
        run = happy_run(self.root)
        run.summary(7, 8)
        self.assertTrue(any("summary" in f for f in self.verify(run)))

    def test_empty_summary_fails(self):
        run = happy_run(self.root)
        run.summary(0, 0)
        self.assertTrue(any("summary" in f for f in self.verify(run)))

    def test_unreadable_directory_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(Path(self.root) / "missing")]), 2)

    def test_directory_without_summary_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([self.root]), 2)

    def test_main_exit_codes_for_verified_and_failed_runs(self):
        from unittest import mock

        run = happy_run(self.root)
        directory = run.finish()
        with mock.patch("scripts.verify_live_run.http_json", side_effect=lambda url, body=None, headers=None, **kw: __import__("simulation.clients", fromlist=["http_json"]).http_json(url, body, headers, opener=run.services)), \
                mock.patch.dict("os.environ", ENV, clear=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(directory)]), 0)
            run.services.bills[("db_S1", 41)] = {"state": "draft", "amount_total": 1.0, "amount_residual": 1.0}
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(directory)]), 1)

    def test_transport_failure_is_a_failure_not_a_crash(self):
        from urllib.error import URLError

        run = happy_run(self.root)
        directory = run.finish()

        def broken(request, timeout=None):
            raise URLError("connection refused http://odoo.test " + ADMIN_KEY)

        failures = verify_run(directory, environ=ENV, opener=broken, sleeper=lambda s: None)
        self.assertTrue(any("audit" in f for f in failures))
        self.assertTrue(any("state" in f for f in failures))
        self.assertNotIn(ADMIN_KEY, "\n".join(failures))

    def test_missing_admin_key_is_a_state_failure(self):
        run = happy_run(self.root)
        directory = run.finish()
        env = {k: v for k, v in ENV.items() if k != "PORTAUTH_FINANCE_ADMIN_KEY"}
        failures = verify_run(directory, environ=env, opener=run.services, sleeper=lambda s: None)
        self.assertTrue(any("state" in f for f in failures))

    def test_denied_decision_that_was_executed_fails(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [
            decision("Odoo", "sim:post", "PERMIT", "committed", "a-post"),
            decision("Odoo", "sim:pay", "DENY", "committed", "a-pay", "amount"),
        ], [("post", "Odoo"), ("pay", "Odoo")], {"state": "posted", "amount_total": 5245.0, "amount_residual": 0.0})
        failures = self.verify(run)
        self.assertTrue(any("S1 Odoo" in f and "decision" in f for f in failures))

    def test_denied_decision_that_was_not_executed_passes(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [decision("Odoo", "sim:post", "DENY", "denied", "a-post", "x")], [("post", "Odoo")],
                     {"state": "draft", "amount_total": 1.0, "amount_residual": 1.0})
        self.assertEqual(self.verify(run), [])

    def test_scenario_with_no_decisions_fails(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [], [], {"state": "draft", "amount_total": 1.0, "amount_residual": 1.0})
        self.assertTrue(any("S1" in f and "evidence" in f for f in self.verify(run)))

    def test_summary_scenario_without_evidence_fails(self):
        run = happy_run(self.root)
        (run.directory / "evidence" / "S1.json").unlink()
        failures = self.verify(run)
        self.assertTrue(any("S1" in f and "evidence" in f for f in failures))

    def test_summary_scenario_without_binding_fails(self):
        run = happy_run(self.root)
        (run.directory / "private" / "S1.json").unlink()
        failures = self.verify(run)
        self.assertTrue(any("S1" in f and "binding" in f for f in failures))

    def test_summary_scenario_with_no_files_fails(self):
        run = happy_run(self.root)
        run.scenario_ids.append("S2")
        run.counts = (2, 2)
        failures = self.verify(run)
        self.assertTrue(any("S2" in f and "evidence" in f for f in failures))
        self.assertTrue(any("S2" in f and "binding" in f for f in failures))

    def test_evidence_and_binding_scenarios_must_match(self):
        run = happy_run(self.root)
        (run.directory / "evidence" / "S9.json").write_text(json.dumps({"decisions": [
            decision("Odoo", "sim:x", "DENY", "denied", "a-x", "c")]}))
        run.services.audits[("engine.test:3200", "a-x")] = signed("deny")
        failures = self.verify(run)
        self.assertTrue(any("S9" in f and "binding" in f for f in failures))

    def test_summary_without_scenario_list_fails(self):
        run = happy_run(self.root)
        directory = run.finish()
        (directory / "summary.json").write_text(json.dumps({"passed": 1, "total": 1}))
        failures = verify_run(directory, environ=ENV, opener=run.services, sleeper=lambda s: None)
        self.assertTrue(any("summary" in f for f in failures))

    def test_audit_record_reused_by_different_decisions_fails(self):
        run = RunFixture(self.root)
        run.summary(1, 1)
        run.scenario("S1", [
            decision("Odoo", "sim:post", "PERMIT", "committed", "a-shared"),
            decision("Odoo", "sim:pay", "PERMIT", "committed", "a-shared"),
        ], [("post", "Odoo"), ("pay", "Odoo")], {"state": "posted", "amount_total": 100.0, "amount_residual": 0.0})
        failures = self.verify(run)
        self.assertEqual(len([f for f in failures if "reused" in f]), 1, failures)
        self.assertTrue(any(f.startswith("S1 Odoo: audit:") and "reused" in f for f in failures))
        for secret in ("sim:post", "sim:pay", "a-shared"):
            self.assertNotIn(secret, " ".join(failures))

    def test_audit_record_reused_across_scenarios_fails(self):
        run = RunFixture(self.root)
        run.summary(2, 2)
        bill = {"state": "posted", "amount_total": 100.0, "amount_residual": 100.0}
        run.scenario("S1", [decision("Odoo", "sim:post", "PERMIT", "committed", "a-shared")], [("post", "Odoo")], bill)
        run.scenario("S2", [decision("Odoo", "sim:post2", "PERMIT", "committed", "a-shared")], [("post", "Odoo")], bill)
        self.assertTrue(any("reused" in f for f in self.verify(run)))

    def test_same_decision_listed_twice_is_not_audit_reuse(self):
        run = happy_run(self.root)
        evidence = run.directory / "evidence" / "S1.json"
        data = json.loads(evidence.read_text())
        data["decisions"].append(dict(data["decisions"][1]))
        evidence.write_text(json.dumps(data))
        self.assertEqual([f for f in self.verify(run) if "reused" in f], [])

    def test_failures_never_echo_secrets(self):
        run = happy_run(self.root, {"state": "draft", "amount_total": 5245.0, "amount_residual": 5245.0})
        run.services.audits[("engine.test:3200", "a-post")] = (
            200, {"verified": False, "error": "bad " + CHAIN_SECRET + " sim:post " + ADMIN_KEY})
        text = "\n".join(self.verify(run))
        self.assertTrue(text)
        for secret in (ADMIN_KEY, CHAIN_SECRET, "sim:post", "sim:pay", "sim:remit", "Bearer"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
