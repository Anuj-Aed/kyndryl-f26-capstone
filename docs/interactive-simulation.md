# Step-by-step simulation demos

The `--step-by-step` setting adds browser-controlled execution to the existing
scenario runner. The existing `--suite demo`, `--suite full`, `--scenario`,
`--watch` and `--pace` settings keep their automatic behavior when this new flag
is omitted. Scenario titles and presenter messages use plain language. Purchase amounts,
business permissions, verifier rules and expected scenario outcomes are unchanged.

## Start a walkthrough

From the project virtual environment, with the integrated services running:

```bash
source .portauth/keys.env
source .portauth/integration.env

# Use the new supplier Odoo if running the optional local trial.
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070

# One successful purchase, waiting for your browser approval at every stage.
python -m simulation.run --scenario S01 --step-by-step --port 0
```

Open the localhost URL printed by the runner. `--step-by-step` starts the browser
server automatically; `--watch` is optional. Port 0 selects a free local port.
Use the same flag with `--suite demo` for S01–S04 or `--suite full` for all eight
scenarios, including the deliberate rejection and replay examples.

## Present the flow

The browser shows the upcoming step, role, scenario and a **Run next step**
button. Each click releases exactly that one announced stage. The button is
disabled while it runs; the next stage pauses again. No approvals are queued.
Duplicate clicks, stale requests and competing browser tabs cannot release a
future step.

The runner pauses for:

1. Read-only service preflight.
2. Scenario introduction and supplier offer.
3. Isolated record setup and root issuance.
4. Each signed, narrowed credential handoff, with a description of the limits.
5. Each business action: PO amendment, supplier acceptance, bill posting,
   payment, payment replay when applicable, and remittance.
6. Deliberate unknown-issuer, tampering and expiry fixture preparation.
7. Native evidence/state verification, and then the next scenario.

A stage includes its normal internal validation and native result checks. For
example, the payment stage creates/reuses the wizard, submits payment, then
checks its native outcome. It does not pause inside an Odoo transaction.
You can inspect Caldwell and Brenner in other tabs while a stage is paused.

**APPROVED** means the presenter allowed the next demo step to run. **PERMIT**
still comes from the receiver's real PortAuth verifier. Human step approval
cannot override a denial or change an amount, journal, credential or action.

Credential clocks keep running while paused. In particular, Payments' 30-minute
window starts when that delegated credential is minted. Minting happens after
its delegation step is approved; the runner never silently refreshes an expired
credential or disables verification for a presentation.

## Presenter messages

Each upcoming action explains who is acting, what they are requesting and which
company checks permission. Handoffs describe how authority gets narrower.
Results explain the saved business change or the reason a request was blocked,
including its effect on the remaining purchase steps. Payment messages distinguish
an Odoo payment record from a real bank transfer; Brenner receives a payment notice.

The browser uses **Your turn**, **Step started**, **Allowed**, **Blocked** and
**Verified** as plain-language labels. Starting a step only lets the demo run;
it does not bypass PortAuth. A deliberately blocked request can still belong to
a verified scenario. Expand **Technical details** under an action result to see
its original status, denial field, decision/audit identifiers and response time.
The event log and reports retain the original machine-readable fields.

## Reports and lifecycle

`manifest.json` records `execution_mode=step_by_step`. The public timeline records
PAUSED and APPROVED events for diagnostics; the browser hides these presenter-control
entries and shows the actual agent/company activity. Normal private evidence/report generation stays
unchanged. The control token is not written into public events or manifests.
Continue using `scripts.verify_live_run` to verify a completed run independently.

Closing or reloading the browser does not advance the runner. Reopen the same
URL to continue while the terminal process is alive. Ctrl+C interrupts the run;
the timeline remains available, and another Ctrl+C closes it. Committed business
actions remain committed. Restart with a fresh run ID rather than replaying a
partially completed financial sequence. A replay-only `simulation.watch` server
is read-only and cannot resume business execution.

## Local control boundary and checks

The server binds to loopback. Next-step requests require its unpredictable
per-run token, the exact pending step ID, JSON content, and a matching loopback
Host/Origin. It exposes one release operation, not a general business API. Stale
IDs return 409; finished runs refuse new approvals. Private bindings, credentials
and native exports remain outside its route allowlist.

Validation on October 29, 2026: all 158 simulation tests and 274 host tests passed.
The new tests cover paused setup/actions, duplicate and future approvals,
interruption, host/origin/token refusal, read-only timelines, and all eight
existing scenario outcomes under manual control. A separate live guided run
completed S01–S08 against actual Caldwell and Brenner Odoo services with distinct
PortAuth engines; signed audits and persisted financial state independently
verified. The browser Next button was exercised and its running/finished states
were checked.

## Agent-first offer walkthrough

For a human-started purchase agent that waits for Brenner's offer and checks both
companies before either order update, use `--offer-driven --scenario S01 --port 0`.
See [the offer-driven walkthrough](offer-driven-simulation.md) for its seven-stage
flow, safety-test variants and separate-database failure behavior.
