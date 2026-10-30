"""Real stack measurements for the evaluation plan. No mock transport fallback."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from statistics import mean
from threading import Barrier
from uuid import uuid4
import os
import time

from evaluation.cases import ADVERSARIAL_CASES
from evaluation.report import counted
from portauth_chain.authorization import authorize
from portauth_chain.fixtures import payment_context
from portauth_chain.issue_root import issue_request
from portauth_chain.profiles import AGENTS, AuthorizationContext, root_claims
from portauth_chain.registration import register_chain, register_fixture_prefixes
from portauth_chain.tokens import decode_unverified
from scripts.verify_live_run import _check_audit, verify_run
from simulation.clients import IntegrationError
from simulation.events import private_json
from simulation.run import main as simulation_main
from simulation.tests.live_security_suite import new_case, assert_refused, registry

SAFE_ERRORS = {f.expected_error for f in ADVERSARIAL_CASES} | {
    "verifier_unavailable", "invalid_response", "invalid_input", None,
}


def namespace(stage):
    return f"evaluation-{uuid4().hex[:12]}-{stage}"


def require(condition, message):
    if not condition:
        raise IntegrationError(message)


def engine_urls():
    return {"odoo": os.environ.get("PORTAUTH_ENGINE_URL", "http://127.0.0.1:3200").rstrip("/"),
            "brenner": os.environ.get("PORTAUTH_BRENNER_ENGINE_URL", "http://127.0.0.1:3400").rstrip("/")}


def verified(url, result, expected, error=None):
    if (result.http_status is None or result.http_status >= 500 or not result.decision_id
            or result.allowed != expected or result.response.get("decision") != ("allow" if expected else "deny")
            or result.error != error):
        return False
    return _check_audit(url, {"audit_record_id": result.decision_id,
                             "status": "PERMIT" if expected else "DENY"}, None, time.sleep) is None


def evaluate(url, chain, context):
    fields = dict(context)
    return authorize(credentials=chain, presenter_id=AGENTS["payments"],
                     operation=fields.pop("action"), resource=fields.pop("resource"),
                     context=fields, engine_url=url, timeout=10)


def payment_request(binding):
    ctx = AuthorizationContext(binding["po_ref"], str(binding["line_id"]), 50.0, "USD")
    return ctx, {**payment_context(ctx), "billId": str(binding["bill_id"])}


def workflows(directory, log):
    rows = []
    prefix = namespace("workflow")
    for number in range(1, 11):
        name = f"{prefix}-{number:02d}"
        code = simulation_main(["--scenario", "S01", "--output", str(directory), "--run-id", name], stream=log)
        failures = verify_run(directory / name, environ=os.environ) if code == 0 else ["workflow failed"]
        rows.append({"case": f"workflow-{number:02d}", "passed": code == 0 and not failures,
                     "evidence_directory": str((directory / name).relative_to(directory.parent.parent))})
        print(f"  Workflows: {number}/10 complete", flush=True)
    return counted(sum(r["passed"] for r in rows), len(rows), 10, 100), rows


def integration(backend, metadata, directory):
    binding, proposal, chain, _ = new_case(backend, metadata["audiences"], namespace("integration"))
    register_chain(chain)
    private_json(directory / "binding.json", binding)
    private_json(directory / "chain.json", chain)
    rows, actions, decisions, audits = [], [], set(), set()
    url = engine_urls()["odoo"]
    for number in range(100):
        key = f"evaluation:{binding['namespace']}:{number}"
        started = time.perf_counter()
        try:
            result = backend.perform("amend", binding, proposal, chain[:2], key)
            elapsed = (time.perf_counter() - started) * 1000
            state = backend.snapshot(binding)
            duplicate = result.decision_id in decisions or result.audit_record_id in audits
            decisions.add(result.decision_id)
            audits.add(result.audit_record_id)
            passed = (result.status == "PERMIT" and result.outcome == "committed" and not duplicate
                      and bool(result.decision_id) and bool(result.audit_record_id)
                      and Decimal(state["po_unit_price"]) == Decimal(proposal["unit_price"])
                      and state["product_ref"] == proposal["product_ref"]
                      and _check_audit(url, {"audit_record_id": result.audit_record_id, "status": "PERMIT"}, None, time.sleep) is None)
            actions.append({"checkpoint": "amend", "receiver": "Odoo", "idempotency_key": key,
                            "status": result.status, "constraint": result.constraint,
                            "decision_id": result.decision_id, "audit_record_id": result.audit_record_id,
                            "outcome": result.outcome})
            rows.append({"case": f"request-{number + 1:03d}", "passed": passed, "latency_ms": elapsed})
        except Exception as exc:
            # Each key is submitted once. An uncertain request is never retried.
            rows.append({"case": f"request-{number + 1:03d}", "passed": False, "error": type(exc).__name__})
        if (number + 1) % 20 == 0:
            print(f"  Integration: {number + 1}/100 requests complete", flush=True)
    # Independent re-read: every successful request must have its own matching native receipt.
    evidence = backend.export_evidence(binding, actions)
    private_json(directory / "evidence.json", evidence)
    for action in actions:
        matches = [d for d in evidence["decisions"] if d.get("receiver") == "Odoo"
                   and d.get("idempotency_key") == action["idempotency_key"]]
        if len(matches) != 1 or any(matches[0].get(k) != action[k] for k in
                                  ("status", "constraint", "decision_id", "audit_record_id", "outcome")):
            # Mark only that request failed, preserving the denominator of 100.
            number = int(action["idempotency_key"].rsplit(":", 1)[1])
            rows[number]["passed"] = False
    return counted(sum(r["passed"] for r in rows), len(rows), 100, 95), rows


def attacks(backend, metadata, directory):
    binding, _, valid, signers = new_case(backend, metadata["audiences"], namespace("attacks"))
    register_chain(valid)
    private_json(directory / "binding.json", binding)
    ctx, context = payment_request(binding)
    urls = engine_urls()
    require(len(set(urls.values())) == 2, "Two distinct engine endpoints required")
    controls = {name: verified(url, evaluate(url, valid, context), True) for name, url in urls.items()}
    require(all(controls.values()), "Both engines must permit the positive control")
    rows = []
    for fixture in ADVERSARIAL_CASES:
        root = binding["root"]
        now = datetime.now(timezone.utc)
        if fixture.name == "wrong_audience":
            claims = root_claims(ctx, now)
            claims["aud"] = "urn:portauth:receiver:unknown"
            status, issued = registry("/credentials/issue", issue_request(claims))
            require(status == 201, "Could not issue wrong-audience control")
            root = issued["credential"]
        chain = fixture.build(signers, ctx, now, root, bill_id=str(binding["bill_id"]))
        private_json(directory / "chains" / (fixture.name + ".json"), chain)
        register_fixture_prefixes(chain)
        for name, url in urls.items():
            result = evaluate(url, chain, context)
            rows.append({"case": fixture.name, "organization": name,
                         "passed": verified(url, result, False, fixture.expected_error),
                         "unexpected_permit": result.allowed, "expected_error": fixture.expected_error,
                         "actual_error": result.error if result.error in SAFE_ERRORS else "unexpected_error"})
        print(f"  Adversarial: {fixture.name} checked at both engines", flush=True)
    return rows, controls


def revocations(backend, metadata, directory):
    rows = []
    for case, index, route in (("revoked_root", 0, "/credentials/revoke"),
                               ("revoked_child", 1, "/credentials/delegations/revoke")):
        binding, proposal, chain, _ = new_case(backend, metadata["audiences"], namespace(case))
        register_chain(chain)
        private_json(directory / (case + ".json"), binding)
        _, context = payment_request(binding)
        require(all(verified(url, evaluate(url, chain, context), True) for url in engine_urls().values()),
                "Revocation control must permit before it is revoked")
        status, body = registry(route, {"credentialId": decode_unverified(chain[index])["jti"]})
        require(status == 200 and body.get("revoked") is True, "Revocation was not confirmed")
        # Existing checks verify both actual business receivers, signed denial audits,
        # and unchanged persisted business state, not just direct engine responses.
        decisions = assert_refused(backend, binding, proposal, chain[:2], "credential_revoked")
        private_json(directory / (case + "-evidence.json"), decisions)
        rows.extend({"case": case, "organization": d["receiver"].lower(), "passed": True} for d in decisions)
    return rows


def authorization_samples(url, chain, context, *, concurrent=False, clock=time.perf_counter):
    gate = Barrier(20) if concurrent else None

    def sample(number):
        try:
            if gate:
                gate.wait(timeout=15)
            start = clock()
            result = evaluate(url, chain, context)
            elapsed = (clock() - start) * 1000
            return {"case": number, "latency_ms": elapsed, "passed": verified(url, result, True)}
        except Exception as exc:
            return {"case": number, "passed": False, "error": type(exc).__name__}

    if concurrent:
        with ThreadPoolExecutor(max_workers=20) as pool:
            return list(pool.map(sample, range(20)))
    return [sample(number) for number in range(20)]


def performance(backend, metadata, directory, record):
    binding, _, chain, _ = new_case(backend, metadata["audiences"], namespace("performance"))
    register_chain(chain)
    private_json(directory / "binding.json", binding)
    private_json(directory / "chain.json", chain)
    _, context = payment_request(binding)
    for name, url in engine_urls().items():
        rows = authorization_samples(url, chain, context)
        avg = mean(r["latency_ms"] for r in rows) if all("latency_ms" in r for r in rows) else None
        passed = all(r["passed"] for r in rows) and avg is not None and avg < 5000
        record("latency_" + name, {"status": "PASS" if passed else "FAIL",
               "observed": f"{avg:.2f} ms average; {sum(r['passed'] for r in rows)}/20 verified" if avg is not None else "Incomplete timing samples"}, rows)
        rows = authorization_samples(url, chain, context, concurrent=True)
        record("concurrency_" + name, counted(sum(r["passed"] for r in rows), len(rows), 20, 99), rows)
