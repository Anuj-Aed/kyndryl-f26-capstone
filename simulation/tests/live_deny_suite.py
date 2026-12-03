"""Named live deny suite (W10.2): every WBS deny fixture at the real Odoo payment boundary.

Run: python -m simulation.tests.live_deny_suite [--output DIR] [--run-id ID]
Requires the integrated stack and the variables scripts/integration_env.py writes
(PORTAUTH_SIMULATION_BRIDGE and PORTAUTH_SIMULATION_EVIDENCE_PROVIDER among them).
The module name avoids test*.py so offline discovery never collects these live tests.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import os
import re
import sys
import time
import unittest
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from portauth_chain.fixtures import DENY_FIXTURES, INGRESS_ENFORCED, DenyFixture, build_valid_chain
from portauth_chain.keys import KEY_NAMES, load_private_jwk
from portauth_chain.profiles import AuthorizationContext
from simulation import seed
from simulation.buyer import accounts_payable, coordinator, procurement
from simulation.clients import ActionResult, IntegrationError, LiveBackend
from simulation.events import Events, print_progress, private_json
from simulation.report import write_report
from simulation.run import DEFAULT_OUTPUT, scenario_request
from simulation.task import SNAPSHOT_FIELDS, Task, checked_snapshot
from simulation.validate import COUNTS, Dataset, money

SCENARIO = "DENY"
RECEIVER = "Odoo"
ROLE = "Caldwell / Payments"
EVIDENCE_PROVIDER = "PORTAUTH_SIMULATION_EVIDENCE_PROVIDER"
INGRESS_PREFIX = "PortAuth ingress:"
# Ingress refuses before any guard or engine runs, so there is no PortAuth verdict to report.
INGRESS_STATUS, INGRESS_REASON = "REFUSED", "ingress_refused"
# PROVIDERS.md: `{}` and these outcomes mean "not resolved yet", which the decision-count delta settles.
NON_FINAL_OUTCOMES = frozenset({"pending", "in_progress", "unknown"})
DECISION_BUDGET_SECONDS = 10.0
EXPORT_MATCH_FIELDS = ("status", "decision_id", "audit_record_id", "outcome")
BUSINESS_FIELDS = SNAPSHOT_FIELDS - {"payment_decision_count"}
FIXTURES = {fixture.name: fixture for fixture in DENY_FIXTURES}


def deny_key(namespace: str, fixture_name: str) -> str:
    # Keep the suite run searchable in the Odoo authorization-decision view.
    suffix = hashlib.sha256(f"{namespace}:{RECEIVER}:deny:{fixture_name}".encode()).hexdigest()[:12]
    return f"sim:{namespace}:deny:{fixture_name}:{suffix}"


@dataclass
class LiveDenyContext:
    backend: LiveBackend
    evidence: Any
    task: Task
    binding: dict
    ctx: AuthorizationContext
    signers: dict
    directory: Path
    events: Events
    actions: list[dict]
    rows: list[dict]


def _safe(exc: BaseException, fallback: str) -> str:
    # Responses and credentials can appear in exception text; only our own messages are shown.
    return str(exc) if isinstance(exc, (IntegrationError, AssertionError)) else f"{type(exc).__name__}: {fallback}"


def _import_evidence_provider(environ):
    module = environ.get(EVIDENCE_PROVIDER)
    if not module:
        raise IntegrationError(f"Missing {EVIDENCE_PROVIDER}; write it with scripts/integration_env.py --write")
    try:
        provider = importlib.import_module(module)
    except ImportError:
        raise IntegrationError(f"Cannot import {EVIDENCE_PROVIDER}") from None
    if not callable(getattr(provider, "resolve_action", None)):
        raise IntegrationError("evidence provider is missing resolve_action()")
    return provider


def open_context(environ, output: Path, run_id: str) -> LiveDenyContext:
    """Seed one S01 order and drive it to a posted, unpaid bill that every fixture then tries to pay."""
    backend = LiveBackend(environ=environ)
    metadata = backend.preflight()
    evidence = _import_evidence_provider(environ)
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = output / run_id
    directory.mkdir(mode=0o700)
    events = Events(directory)
    try:
        request = scenario_request(Dataset(), "S01", f"{run_id}-{SCENARIO}")
        events.emit(SCENARIO, "Administrative seed", "START", "Create an isolated order and bill for the deny fixtures")
        binding = seed.prepare(backend, request, metadata["audiences"])
        private_json(directory / "private" / f"{SCENARIO}.json", binding)
        # The verifier keys START events by scenario, so the baseline runs under the DENY scenario ID.
        task = Task(scenario={**request["scenario"], "scenario_id": SCENARIO}, order=request["order"],
                    policy=request["policy"], proposal=dict(request["offer"]), binding=binding,
                    backend=backend, events=events, environ=environ)
        coordinator.start(task)
        if not (procurement.amend(task) and procurement.submit(task) and accounts_payable.post(task)):
            raise IntegrationError("deny-suite baseline could not reach a posted, unpaid bill")
        order = request["order"]
        ctx = AuthorizationContext(binding["po_ref"], str(binding["line_id"]),
                                   float(money(order["original_unit_price"])), order["currency"])
        signers = {name: load_private_jwk(name, environ) for name in KEY_NAMES}
    except BaseException as exc:
        detail = _safe(exc, "deny-suite baseline failed")
        events.emit(SCENARIO, "Scenario", "ERROR", detail)
        write_report(directory, [], [{"scenario_id": SCENARIO, "passed": False, "detail": detail}])
        events.close()
        raise
    events.emit(SCENARIO, "Administrative seed", "READY", f"{binding['po_ref']}: bill posted and unpaid")
    return LiveDenyContext(backend=backend, evidence=evidence, task=task, binding=binding, ctx=ctx, signers=signers,
                           directory=directory, events=events, actions=[], rows=[])


def submit_fixture(context: LiveDenyContext, fixture: DenyFixture) -> None:
    """Present one deny fixture to Odoo's payment action and require its stated, side-effect-free denial.

    Raises AssertionError for a wrong verdict and IntegrationError for an outage or uncertain outcome.
    """
    ingress = fixture.name in INGRESS_ENFORCED
    row = {"scenario_id": SCENARIO, "checkpoint": fixture.name,
           "expected_status": INGRESS_STATUS if ingress else "DENY", "actual_status": "",
           "expected_constraint": INGRESS_REASON if ingress else (fixture.expected_constraint or fixture.expected_error), "actual_constraint": "",
           "decision_seconds": "", "passed": False, "failure": "", "decision_id": "", "audit_record_id": ""}
    try:
        _deny(context, fixture, ingress, row)
    except BaseException as exc:
        row["failure"] = _safe(exc, "fixture could not be checked")
        context.events.emit(SCENARIO, ROLE, "FAIL", f"{fixture.name}: {row['failure']}", checkpoint="pay", receiver=RECEIVER)
        if isinstance(exc, (AssertionError, IntegrationError)):
            raise
        # Provider exception text can carry responses or credentials, and unittest prints whatever is raised.
        raise IntegrationError(row["failure"]) from None
    finally:
        context.rows.append(row)


def _deny(context: LiveDenyContext, fixture: DenyFixture, ingress: bool, row: dict) -> None:
    backend, binding, proposal, name = context.backend, context.binding, context.task.proposal, fixture.name
    key = deny_key(binding["namespace"], name)
    bill, now = str(binding["bill_id"]), datetime.now(timezone.utc)
    status, wizard = backend.rpc(binding, "payments", "account.payment.register", "create", {
        "vals_list": [{"journal_id": binding["journal_ids"][proposal["journal_code"]],
                       "amount": float(proposal["total"])}],
        "context": {"active_model": "account.move", "active_ids": [binding["bill_id"]],
                    "active_id": binding["bill_id"]}},
        build_valid_chain(context.signers, context.ctx, now, binding["root"], bill_id=bill,
                          product_id=binding["substitute_product_id"]), key + ":wizard")
    if status != 200 or not isinstance(wizard, list) or len(wizard) != 1 or type(wizard[0]) is not int:
        raise IntegrationError(f"{name}: payment wizard could not be prepared; protected payment was not submitted")

    before = checked_snapshot(backend, binding)
    context.events.emit(SCENARIO, ROLE, "START", f"{name}: {fixture.proves}",
                        checkpoint="pay", receiver=RECEIVER, idempotency_key=key)
    from portauth_chain.registration import register_fixture_prefixes
    fixture_root = binding["root"]
    if name in {"wrong_audience", "wrong_vendor"}:
        from portauth_chain.issue_root import issue_request
        from portauth_chain.profiles import root_claims
        from simulation.clients import http_json
        claims = root_claims(context.ctx, now)
        if name == "wrong_audience":
            claims["aud"] = "urn:portauth:receiver:unknown"
        else:
            vendor = next(item for item in claims["constraints"] if item.get("field") == "vendorRef")
            vendor["allowed"] = ["V-OTHER"]
        root_status, issued = http_json(os.environ.get("PORTAUTH_ISSUER_URL", "http://127.0.0.1:3100") + "/credentials/issue",
            issue_request(claims), {"Authorization": "Bearer " + os.environ.get("PORTAUTH_ISSUER_KEY", "dev-issuer-key-change-me")})
        if root_status != 201:
            raise IntegrationError("Issuer could not create the requested denial fixture")
        fixture_root = issued["credential"]
    fixture_chain = fixture.build(context.signers, context.ctx, now, fixture_root, bill_id=bill,
                                  product_id=binding["substitute_product_id"])
    register_fixture_prefixes(fixture_chain, environ=context.backend.env)
    request_started = time.monotonic()
    status, body = backend.rpc(binding, "payments", "account.payment.register", "action_create_payments",
                               {"ids": [wizard[0]], "context": {"active_model": "account.move",
                                                                "active_ids": [binding["bill_id"]]}},
                               fixture_chain, key)
    elapsed = time.monotonic() - request_started
    row["decision_seconds"] = round(elapsed, 3)
    if elapsed > DECISION_BUDGET_SECONDS:
        raise AssertionError(f"{name}: Controller-visible refusal exceeded {DECISION_BUDGET_SECONDS:g}s budget")
    if status in (200, 201):
        row["actual_status"] = f"HTTP_{status}"
        raise AssertionError(f"{name}: unexpected permit")
    if status != 403:
        row["actual_status"] = "ERROR"
        raise IntegrationError(f"{name}: unexpected HTTP {status}; not a policy denial")

    action = {"fixture": name, "checkpoint": "pay", "receiver": RECEIVER, "idempotency_key": key}
    if ingress:
        message = body.get("message") if isinstance(body, dict) else None
        if not isinstance(message, str) or not message.startswith(INGRESS_PREFIX):
            raise AssertionError(f"{name}: HTTP 403 was not an Odoo ingress refusal")
        record = context.evidence.resolve_action("pay", binding, key, 403, body)
        if not isinstance(record, dict):
            raise IntegrationError(f"{name}: evidence provider returned an invalid record")
        # An unresolved record is not a decision; the unchanged payment_decision_count below is the proof of absence.
        if record and record.get("outcome") not in NON_FINAL_OUTCOMES:
            raise AssertionError(f"{name}: a native decision exists behind the ingress refusal")
        action.update(status=INGRESS_STATUS, constraint=INGRESS_REASON, decision_id="", audit_record_id="", outcome="")
        context.actions.append(action)
        row.update(actual_status=INGRESS_STATUS, actual_constraint=INGRESS_REASON)
        new_decisions = 0
    else:
        native = backend.bridge.resolve_action("pay", binding, key, 403, body)
        try:
            result = ActionResult(**native)
        except TypeError:
            raise IntegrationError(f"{name}: native evidence has an unexpected shape") from None
        except IntegrationError as exc:
            raise IntegrationError(f"{name}: {exc}") from None
        action.update(status=result.status, constraint=result.constraint, decision_id=result.decision_id,
                      audit_record_id=result.audit_record_id, outcome=result.outcome)
        context.actions.append(action)
        row.update(actual_status=result.status, actual_constraint=result.constraint,
                   decision_id=result.decision_id, audit_record_id=result.audit_record_id)
        if result.status != "DENY":
            raise AssertionError(f"{name}: native verdict {result.status}, expected DENY")
        expected_constraint = fixture.expected_constraint or fixture.expected_error
        if result.constraint != expected_constraint:
            raise AssertionError(f"{name}: denied for {result.constraint!r}, expected {expected_constraint!r}")
        if not result.decision_id or not result.audit_record_id:
            raise AssertionError(f"{name}: denial has no native decision and audit record")
        if result.outcome != "denied":
            raise AssertionError(f"{name}: denial outcome {result.outcome!r}, expected 'denied'")
        new_decisions = 1

    after = checked_snapshot(backend, binding)
    row.update({field: after[field] for field in COUNTS})
    if after["payment_decision_count"] != before["payment_decision_count"] + new_decisions:
        raise AssertionError(f"{name}: expected {new_decisions} new payment decision(s), "
                             f"found {after['payment_decision_count'] - before['payment_decision_count']}")
    if any(before[field] != after[field] for field in BUSINESS_FIELDS):
        raise AssertionError(f"{name}: denial changed business state")
    row["passed"] = True
    context.events.emit(SCENARIO, ROLE, "DENY", f"{name}: {row['actual_constraint']}; bill still unpaid",
                        checkpoint="pay", receiver=RECEIVER, decision_id=row["decision_id"],
                        audit_record_id=row["audit_record_id"])


def _require_export_matches(evidence: Any, engine_rows: list[dict]) -> None:
    """The exported native records must carry what submit_fixture resolved for each engine denial."""
    exported = {}
    decisions = evidence.get("decisions") if isinstance(evidence, dict) else None
    for item in decisions if isinstance(decisions, list) else []:
        if isinstance(item, dict):
            exported[(item.get("receiver"), item.get("idempotency_key"))] = item
    mismatched = []
    for action in engine_rows:
        item = exported.get((action["receiver"], action["idempotency_key"]))
        fields = [field for field in EXPORT_MATCH_FIELDS if item is None or item.get(field) != action[field]]
        if fields:
            mismatched.append(f"{action['fixture']} ({'missing record' if item is None else ', '.join(fields)})")
    if mismatched:
        raise IntegrationError("exported evidence does not match the resolved decision: " + "; ".join(mismatched))


class LiveDenyFixtureTests(unittest.TestCase):
    """One named live test per WBS deny fixture; run through main(), which sets `context`."""

    context: LiveDenyContext | None = None

    @classmethod
    def setUpClass(cls):
        if cls.context is None:
            raise IntegrationError("live deny suite needs the integrated stack: python -m simulation.tests.live_deny_suite")

    @classmethod
    def tearDownClass(cls):
        context = cls.context
        if context is None:
            return
        detail, export_failed = "", False
        try:
            # Baseline amend/accept/post decisions back the verifier's bill-state check; ingress rows have no decision.
            engine_rows = [a for a in context.actions if a["fixture"] not in INGRESS_ENFORCED]
            evidence = context.backend.export_evidence(context.binding, context.task.actions + engine_rows)
            private_json(context.directory / "evidence" / f"{SCENARIO}.json", evidence)
            _require_export_matches(evidence, engine_rows)
        except Exception as exc:
            detail, export_failed = _safe(exc, "native evidence could not be exported"), True
        denied = {row["checkpoint"] for row in context.rows if row["passed"]}
        passed = not detail and denied == set(FIXTURES) and all(row["passed"] for row in context.rows)
        detail = detail or (f"{len(denied)}/{len(FIXTURES)} deny fixtures refused for their stated reason "
                            "at the Odoo payment boundary; bill state unchanged")
        write_report(context.directory, context.rows, [{"scenario_id": SCENARIO, "passed": passed, "detail": detail}])
        context.events.emit(SCENARIO, "Scenario", "PASS" if passed else "FAIL", detail)
        if export_failed:
            # Fail the run after the report is written, so the exit code matches summary.json.
            raise IntegrationError(detail)

    def assert_denied(self, name):
        submit_fixture(self.context, FIXTURES[name])

    def test_every_deny_fixture_has_a_named_test(self):
        named = {name[len("test_deny_"):] for name in dir(type(self)) if name.startswith("test_deny_")}
        self.assertEqual(named, {fixture.name for fixture in DENY_FIXTURES})

    def test_deny_widen_added_permission(self):
        self.assert_denied("widen_added_permission")

    def test_deny_widen_raised_amount_cap(self):
        self.assert_denied("widen_raised_amount_cap")

    def test_deny_widen_added_vendor(self):
        self.assert_denied("widen_added_vendor")

    def test_deny_widen_dropped_constraint(self):
        self.assert_denied("widen_dropped_constraint")

    def test_deny_widen_changed_po(self):
        self.assert_denied("widen_changed_po")

    def test_deny_widen_changed_original_price(self):
        self.assert_denied("widen_changed_original_price")

    def test_deny_expired(self):
        self.assert_denied("expired")

    def test_deny_wrong_audience(self):
        self.assert_denied("wrong_audience")

    def test_deny_wrong_vendor(self):
        self.assert_denied("wrong_vendor")

    def test_deny_broken_link(self):
        self.assert_denied("broken_link")

    def test_deny_bad_signature(self):
        self.assert_denied("bad_signature")

    def test_deny_malformed(self):
        self.assert_denied("malformed")

    def test_deny_oversized(self):
        self.assert_denied("oversized")

    def test_deny_unsupported_constraint(self):
        self.assert_denied("unsupported_constraint")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.run_id):
        parser.error("run ID must be 1–64 letters/digits/underscores/hyphens")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", args.run_id, re.IGNORECASE):
        parser.error("run ID cannot be a reserved Windows device name")
    try:
        context = open_context(os.environ, args.output, args.run_id)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print_progress("Cannot start the live deny suite: " + _safe(exc, "preflight/integration failed"), sys.stderr)
        return 2
    LiveDenyFixtureTests.context = context
    try:
        tests = unittest.TestLoader().loadTestsFromTestCase(LiveDenyFixtureTests)
        result = unittest.TextTestRunner(verbosity=2).run(tests)
    except KeyboardInterrupt:
        return 130
    finally:
        LiveDenyFixtureTests.context = None
        context.events.close()
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
