"""Run deterministic Caldwell/Brenner workflows against completed WBS services."""

from __future__ import annotations

import argparse
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from portauth_chain.profiles import d1_claims

from simulation.buyer import accounts_payable, coordinator, payments, procurement
from simulation.clients import IntegrationError, LiveBackend
from simulation.events import Events, print_progress, private_json
from simulation.report import evaluate, write_report
from simulation.seed import prepare
from simulation.supplier import receivables, sales
from simulation.task import Task, checked_snapshot
from simulation.validate import DEFAULT_DATA, Dataset, FixtureError, integer

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / ".portauth" / "simulation"


def execute(task):
    coordinator.start(task)
    if task.scenario["credential_case"] == "unknown_issuer":
        task.wait_step(role="Demo setup", label="Test permission from an unfamiliar organization",
                       message="For this test, use proof of permission issued by an organization Brenner does not trust. The signatures are valid; the test is whether Brenner trusts the issuer.", kind="fixture")
        from portauth_chain.tokens import decode_unverified
        claims = decode_unverified(task.binding.get("unknown_root", ""))
        normal = decode_unverified(task.binding["root"])
        if claims["iss"] == normal["iss"] or any(claims[k] != normal[k] for k in ("sub", "aud", "permissions", "constraints")):
            raise IntegrationError("unknown-root fixture must differ in issuer/signature, not authority")
        task.chain = [task.binding["unknown_root"]]
        task.delegate("coordinator", "procurement", d1_claims)
        task.events.emit(task.id, "Demo setup", "INFO", "The request now carries permission from an unfamiliar organization. Next, ask Brenner to check it independently.")
        procurement.submit(task)
        return
    if task.scenario["credential_case"] == "tampered":
        task.wait_step(role="Demo setup", label="Test altered proof of permission",
                       message="For this test, change the signature on Procurement's proof of permission. Each company will independently check whether the altered proof can be trusted.", kind="fixture")
        parts = task.chain[-1].split(".")
        parts[-1] = ("A" if parts[-1][0] != "A" else "B") + parts[-1][1:]
        task.chain[-1] = ".".join(parts)
        task.events.emit(task.id, "Demo setup", "INFO", "The proof of permission has been deliberately altered. The same altered proof will be sent to both companies.")
    amended = procurement.amend(task)
    if not amended:
        task.events.emit(task.id, "Caldwell / Procurement", "STOP", "Caldwell's purchase order is unchanged. Accounts Payable and Payments will not run because the purchase was blocked.")
        if task.scenario["probe_mode"] == "both_receivers":
            task.events.emit(task.id, "Demo setup", "INFO", "The normal purchase stops here. For this safety test only, send the same request to Brenner to check whether its separate authorization service also blocks it.")
            procurement.submit(task)
        return
    if not procurement.submit(task):
        return
    if not accounts_payable.post(task):
        return
    if not payments.register(task):
        task.events.emit(task.id, "Caldwell / Payments", "STOP", "The finalized bill remains unpaid. Stop here: Brenner will not receive a payment notice for a payment that never happened.")
        return
    if task.scenario["probe_mode"] == "repeat_payment" and not payments.repeat(task):
        return
    payments.remit(task)


def scenario_request(data, scenario_id, namespace):
    """The nine-field seed request for one scenario; `offer` is the supplier quote with its journal code."""
    scenario = dict(data.scenarios[scenario_id])
    order = dict(data.index("buyer/orders")[scenario["order_template_id"]])
    offer = dict(data.index("supplier/offers")[scenario["offer_id"]])
    messages = data.index("supplier/messages", "offer_id")
    quote = sales.offer_quote(offer, messages[offer["offer_id"]], data.tables["supplier/catalog"],
                              data.tables["shared/products"], integer(order["quantity"]))
    quote["journal_code"] = scenario["journal_code"]
    return {"namespace": namespace, "scenario": scenario,
            "order": order, "offer": quote, "companies": data.tables["shared/companies"],
            "products": data.tables["shared/products"], "journals": data.tables["buyer/journals"],
            "bill": next(dict(b) for b in data.tables["buyer/bills"] if b["order_template_id"] == order["order_template_id"]),
            "policy": data.policy}


def run(data, selected, directory, backend, events, environ, pace=0, step_control=None):
    results, outcomes = [], []
    def wait_step(scenario, role, label, message, kind):
        if step_control is not None:
            step_control.wait(scenario=scenario, role=role, label=label, message=message, kind=kind)
    wait_step('', 'Preflight', 'Check the services', 'Check that both companies and their separate PortAuth services are reachable and configured for this demo. No purchase or payment records are created in this step.', 'preflight')
    events.emit("", "Preflight", "START", "Checking the company services and permission checks before starting the purchase.")
    metadata = backend.preflight()
    private_json(directory / "manifest.json", {"run_id": directory.name, "fixture_sha256": data.digest,
                 "started_at": datetime.now(timezone.utc).isoformat(), "scenarios": selected,
                 "services": metadata.get("versions", {}), "audiences": metadata["audiences"],
                 "execution_mode": "step_by_step" if step_control is not None else "automatic"})
    events.emit("", "Preflight", "PASS", "Both companies are ready. Protected requests will use the running authorization services and company records.")
    for scenario_id in selected:
        wait_step(scenario_id, 'Brenner / Sales', 'Review ' + scenario_id,
                  data.scenarios[scenario_id]['description'] + ". Read Brenner's replacement-keyboard offer before beginning the purchase.", 'scenario')
        events.emit(scenario_id, "Scenario", "START", data.scenarios[scenario_id]["description"])
        request = scenario_request(data, scenario_id, f"{directory.name}-{scenario_id}")
        scenario, order, quote = request["scenario"], request["order"], dict(request["offer"])
        events.emit(scenario_id, "Brenner / Sales", "OFFER", quote["message"],
                    source_kind="scripted_scenario")
        task = None
        detail = ""
        scenario_rows = []
        try:
            wait_step(scenario_id, 'Demo setup', 'Prepare a fresh purchase',
                      'Create a separate purchase order and draft bill for this scenario. Set up the teams and issue the Coordinator its initial signed permission for this purchase. No bill is finalized or paid yet.', 'setup')
            events.emit(scenario_id, "Demo setup", "START", "Preparing a separate purchase order, draft bill and team permissions so this scenario does not reuse earlier purchases.")
            binding = prepare(backend, request, metadata["audiences"])
            private_json(directory / "private" / f"{scenario_id}.json", binding)
            task = Task(scenario=scenario, order=order, policy=data.policy, proposal=quote, binding=binding,
                        backend=backend, events=events, environ=environ, pace=pace, step_control=step_control)
            initial = checked_snapshot(backend, binding)
            if (any(initial[k] for k in ("order_count", "posted_bill_count", "payment_count", "remittance_count", "payment_decision_count"))
                    or initial["po_unit_price"] != order["original_unit_price"]
                    or initial["product_ref"] != order["product_ref"] or initial["bill_state"] != "draft"):
                raise IntegrationError("seed did not produce a fresh unchanged baseline")
            events.emit(scenario_id, "Demo setup", "READY", f"The new purchase is ready: {order['quantity']} keyboards at the original ${order['original_unit_price']} each. The bill is still a draft; no supplier order or payment has been created.")
            execute(task)
        except Exception as exc:
            # Responses/credentials can appear in exception text. Log only known safe messages.
            detail = str(exc) if isinstance(exc, IntegrationError) else f"{type(exc).__name__}: task failed; downstream actions stopped"
            events.emit(scenario_id, "Scenario", "ERROR", detail)
        if task is not None:
            try:
                wait_step(scenario_id, 'Result check', 'Check what both companies saved',
                          "Read the authorization records and saved orders, bills, payments and payment notices. Compare them with this scenario's expected outcome, including any deliberate refusals.", 'evidence')
                events.emit(scenario_id, "Result check", "START", "Checking the saved company records and authorization history to confirm what actually happened.")
                evidence = backend.export_evidence(task.binding, task.actions)
                private_json(directory / "evidence" / f"{scenario_id}.json", evidence)
                expected = [dict(row) for row in data.tables["expectations"] if row["scenario_id"] == scenario_id]
                scenario_rows = evaluate(task, expected, evidence)
                results.extend(scenario_rows)
                state = checked_snapshot(backend, task.binding)
                events.emit(scenario_id, "Brenner / Receivables", "STATE", receivables.describe(state))
            except Exception as exc:
                detail = str(exc) if isinstance(exc, IntegrationError) else f"{type(exc).__name__}: native evidence could not be verified"
        passed = bool(scenario_rows) and not detail and all(row["passed"] for row in scenario_rows)
        detail = detail or ("This scenario behaved as intended. The authorization history and saved company records agree with the expected outcome, including any deliberate blocks." if passed else "The saved records or authorization history did not match the expected outcome. Review results.csv for the failed checks.")
        outcomes.append({"scenario_id": scenario_id, "passed": passed, "detail": detail})
        events.emit(scenario_id, "Scenario", "PASS" if passed else "FAIL", detail)
        write_report(directory, results, outcomes)
    passed = write_report(directory, results, outcomes)
    events.emit("", "Run complete", "PASS" if passed else "FAIL",
                f"{sum(s['passed'] for s in outcomes)} of {len(outcomes)} scenarios behaved as intended. A deliberate refusal can be a successful safety test. Reports: {directory}")
    return 0 if passed else 1


def main(argv=None, *, backend=None, environ=None, stream=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--suite", choices=("demo", "full"), default="demo")
    selection.add_argument("--scenario")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    parser.add_argument("--watch", action="store_true", help="serve a live local timeline; keep it open after the run until Ctrl+C")
    parser.add_argument("--offer-driven", action="store_true", help="launch an agent before the supplier offer; check both companies before saving orders (browser-controlled)")
    parser.add_argument("--step-by-step", action="store_true", help="pause for the presenter to advance each scenario, delegation, action and verification step")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--public-origin", help="exact HTTPS origin permitted to operate guided controls through a local reverse proxy")
    parser.add_argument("--pace", type=float, default=0, help="presentation pause before each action (0–5 seconds)")
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    if not math.isfinite(args.pace) or not 0 <= args.pace <= 5:
        parser.error("pace must be between 0 and 5 seconds")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.run_id):
        parser.error("run ID must be 1–64 letters/digits/underscores/hyphens")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", args.run_id, re.IGNORECASE):
        parser.error("run ID cannot be a reserved Windows device name")
    try:
        data = Dataset(args.data)
        selected = [args.scenario or "S01"] if args.offer_driven else [args.scenario] if args.scenario else (list(data.scenarios) if args.suite == "full" else ["S01", "S02", "S03", "S04"])
        if args.offer_driven:
            if args.suite == "full":
                raise FixtureError("offer-driven mode handles one offer; omit --suite full")
            from simulation.offer_demo import SUPPORTED_SCENARIOS
            if len(selected) != 1 or selected[0] not in SUPPORTED_SCENARIOS:
                raise FixtureError("offer-driven mode supports S01, S02, S03 and S07; use the existing runner for billing/payment cases")
        if not set(selected) <= data.scenarios.keys():
            raise FixtureError("unknown scenario ID")
        args.output.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = args.output / args.run_id
        directory.mkdir(mode=0o700)
    except (FixtureError, OSError) as exc:
        print_progress(f"Cannot start simulation: {exc}", stream)
        return 2
    events = Events(directory, stream)
    server = None
    step_control = None
    if args.step_by_step or args.offer_driven:
        from simulation.step_control import StepControl
        step_control = StepControl(events, workflow="offer_driven" if args.offer_driven else "purchase_and_payment")
    code = 2
    try:
        if args.watch or args.step_by_step or args.offer_driven:
            from simulation.watch import start, wait_for_interrupt
            server = start(directory, args.port, step_control=step_control, public_origin=args.public_origin)
            location = args.public_origin or f"http://127.0.0.1:{server.server_port}"
            events.emit("", "Live timeline", "INFO", f"Open {location} in a browser")
        if args.offer_driven:
            from simulation.offer_demo import run_offer_demo
            code = run_offer_demo(data, selected[0], directory, backend or LiveBackend(environ=env), events, env, step_control)
        else:
            code = run(data, selected, directory, backend or LiveBackend(environ=env), events, env, args.pace, step_control=step_control)
    except KeyboardInterrupt:
        events.emit("", "Run interrupted", "ERROR", "The demo stopped. Earlier completed actions remain saved. Check the company records before retrying a payment whose result is uncertain.")
        code = 130
    except Exception as exc:
        detail = str(exc) if isinstance(exc, IntegrationError) else f"{type(exc).__name__}: preflight/integration failed"
        events.emit("", "Run blocked", "ERROR", detail)
        write_report(directory, [], [{"scenario_id": "PREFLIGHT", "passed": False, "detail": detail}])
    finally:
        if step_control is not None:
            step_control.finish(code)
        if server:
            events.emit("", "Live timeline", "INFO", "Timeline remains available; press Ctrl+C to close")
            try:
                wait_for_interrupt()
            except KeyboardInterrupt:
                pass
            server.shutdown()
            server.server_close()
        events.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
