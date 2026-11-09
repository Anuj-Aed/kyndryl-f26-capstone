# Historical implementation handoff: offer-driven simulation

This document describes the earlier interactive offer-driven prototype. Its
branch name, step-by-step UI, and credential-flow notes are historical. The
current tester workflow is in [UAT_README.md](UAT_README.md); the product intent
and first-slice boundaries are in [docs/product-goal.md](docs/product-goal.md).

In the current UAT slice, a Caldwell credential administrator issues the
replenishment grant and starts the automatic run from that credential record.
The run uses the issued grant. Testers do not advance each action or approve an
action that PortAuth permits. See the current UAT guide before using the
historical setup details below.

## What is implemented

### Two actual company applications

- Caldwell Odoo remains on **8069**, using Caldwell PortAuth on **3200**.
- An opt-in **Brenner Odoo** application runs on **8070**, with its own
  PostgreSQL database and volumes. It uses the separate Brenner PortAuth engine
  on **3400**.
- Brenner creates real accepted sales orders and native remittance notices.
  Its protected receiver derives context from its own records and verifies the
  same portable credential chain independently.
- The original supplier receiver on **3300** and the original simulation suites
  remain available. Selecting 8070 is an explicit environment setting.

Details: [Brenner Odoo trial](docs/brenner-odoo-local.md).

### Original interactive mode and clearer explanations

- `--step-by-step` pauses the original workflow before setup, delegation,
  protected actions and result checks.
- The browser's **Run next step** releases one pending step. It does not grant
  business authority or bypass PortAuth.
- Messages explain who is acting, what changes, why a request was blocked, and
  what happens next. IDs and raw verdicts remain in expandable technical details
  and machine-readable reports.
- Automatic execution remains the default when interactive flags are omitted.

Details: [interactive simulation](docs/interactive-simulation.md).

### New offer-driven mode

`--offer-driven` adds the requested sequence as a separate walkthrough:

1. Human starts the buyer agent with signed, limited purchase permission.
2. The agent waits; Brenner announces that next week's keyboard order is
   unavailable and publishes a replacement offer to the scripted JSON mailbox.
3. The agent reads the offer and checks its own product, operation, amount,
   price-increase and time limits.
4. For an offer within scope, it prepares a **conditional acceptance**.
5. Caldwell Odoo asks Caldwell PortAuth to check the proposed purchase change,
   without saving the order.
6. Brenner receives the conditional acceptance; Brenner Odoo asks its own
   PortAuth engine to check it, without confirming the supplier order.
7. Only after **both checks allow** does the runner request the real purchase
   update and supplier acceptance. Each app re-authorizes at save time. The
   runner then checks saved records and native authorization evidence.

The purchase agent is restricted to PO changes and supplier-order submission.
It cannot post bills or pay them in this new mode. Current demo scope is one
purchase from Brenner, up to **$12,000** and a **5% price increase**, with the
existing credential expiry. Credentials are created before the offer is
published. An out-of-scope offer is declined before any company order write.

New non-mutating application interfaces:

- Caldwell JSON-2: `purchase.order.line.check_offer(ids, vals)`.
- Brenner: `POST /order/check` with the existing acceptance payload and signed
  chain headers.

These preview checks derive context in the receiving application. They do not
create business-write receipts or reserve permission for later use. The normal
write paths still verify the chain, current context and revocation themselves.

Details: [offer-driven design, operation and failures](docs/offer-driven-simulation.md).

## Get this branch

```bash
git fetch origin
git switch --track origin/codex/offer-driven-simulation-handoff
```

If the local branch already exists, switch to it normally instead of creating a
second tracking branch. Do not copy this machine's private `.portauth` files.

## Start on another machine

Prerequisites: Docker Desktop/Compose v2, Git, Bash, and preferably Python 3.11.
The following commands use a macOS/Linux-style virtual environment. On Windows,
use the corresponding `.venv/Scripts` interpreter and Git Bash for shell scripts.
Run these from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export PORTAUTH_PYTHON="$PWD/.venv/bin/python"

# Build/configure the ordinary integrated development stack.
bash scripts/setup_integrated_stack.sh
source .portauth/keys.env
source .portauth/integration.env

# Add the actual supplier Odoo beside the existing services.
# If using a custom Compose project, set this to its real default network.
export PORTAUTH_SHARED_NETWORK="${COMPOSE_PROJECT_NAME:-kyndryl-f26-capstone}_default"
bash scripts/setup_brenner_odoo.sh

# Set this AFTER sourcing integration.env, which otherwise selects port 3300.
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070

# New agent-before-offer walkthrough; prints a local URL for manual opening.
python -m simulation.run --offer-driven --scenario S01 --port 0
```

Use the printed URL and advance with **Run next step**. Credential expiry keeps
running while paused. Ctrl+C stops execution; the timeline may remain available
until a second Ctrl+C. Earlier committed company actions remain saved.

Supplier administrator login is generated privately at
`.portauth/brenner-odoo-login.json`. Keys, local API configuration, generated
credentials and reports are gitignored. Setup creates these locally; they are
not part of this handoff.

### Other runs

```bash
# New workflow variants: agent declines price, unknown issuer, altered proof.
python -m simulation.run --offer-driven --scenario S02 --port 0
python -m simulation.run --offer-driven --scenario S03 --port 0
python -m simulation.run --offer-driven --scenario S07 --port 0

# Existing purchase/billing/payment scenarios remain unchanged in scope.
python -m simulation.run --suite full
python -m simulation.run --suite full --step-by-step --port 0
```

Offer-driven mode handles one offer. Do not combine it with `--suite full`.
Payment-specific cases S04–S06/S08 remain in the original runner.

## Evidence and tests completed locally

Validation on October 29, 2026:

- **277 host tests** passed.
- **164 simulation tests** passed, including six new offer-workflow tests.
- **134 Caldwell Odoo tests** passed on a disposable copy of its database.
- **14 Brenner Odoo tests** passed in a separate test database.
- Actual offer-driven S01, S02, S03 and S07 completed with the intended outcomes
  against Caldwell Odoo, Brenner Odoo and the two independent PortAuth engines.
- S02 made no company order requests. S03/S07 were rejected without order writes.
- Actual original S01–S08 still passed after adding the preview endpoints.
- Signed preview audits were independently verified during the new workflow.
  The existing live verifier also passed for the new S01's actual writes and
  for the original eight-scenario regression run.
- Python/browser-JavaScript syntax and `git diff --check` passed.

Run every maintained test/acceptance group against the already-running local
stack with one command:

```bash
bash scripts/test_all.sh
```

It discovers the existing Compose projects/configuration, loads local environment
files, uses Brenner Odoo on port 8070, and prints **FINAL ACCEPTANCE: PASS** only
when all twelve groups pass. This command was run locally and all twelve passed on
October 29, 2026. It includes the unit/offline suites, image pins,
both native Odoo modules, full S01–S08 and signed-audit verification, all four
new offer workflows, live deny fixtures, supplier bypass/concurrency and
revocation/outage checks. It briefly restarts Caldwell and tests an issuer outage;
stop interactive walkthroughs first. Logs and `summary.json` are written privately
to `.portauth/test-runs/<run-id>/`. Python dependencies and the integrated/extra
Odoo stacks must already be set up. The runner does not rebuild/reset your stack.

Useful individual verification commands:

```bash
python -m unittest discover -s tests
python -m unittest discover -s simulation/tests
python -m scripts.check_pins

# Requires the integrated development stack; briefly stops/restarts Caldwell.
bash scripts/test_odoo_module.sh

# Verify a completed run using its fresh, printed run ID.
python -m scripts.verify_live_run .portauth/simulation/<run-id>
```

The six new workflow tests cover launch-before-offer ordering, both checks
before either write, scope refusal, company/credential refusals, partial-save
reporting and audit-verification failure. Native addon tests also ensure that a
successful preview cannot bypass a subsequent revocation denial.

Reports live under `.portauth/simulation/<run-id>/`. The new workflow writes
`offer-result.json`, normal summaries/CSV results and the public timeline;
private subdirectories contain bindings, inbox/outbox messages and evidence.
Do not publish those private artifacts as part of a PR.

## Remaining work and limitations

1. **Separate database commits.** Both initial checks must allow before either
   write is requested. The actual saves are still two independent transactions.
   An expiry, revocation, outage or crash between saves can leave an incomplete
   update. The runner reports `needs_attention`; it does not claim success or
   silently undo/retry a committed purchase. Strict all-or-nothing completion
   needs an application-level coordination and recovery design.
2. **One scripted offer per run.** The process is alive and waiting before the
   supplier message arrives, but this is not a multi-week autonomous daemon or
   external email integration. It does not automatically consume future orders.
   Current credentials bind one purchase; a new purchase needs fresh authority.
3. **Permission setup uses the demo profiles.** There is no new human-facing
   editor for arbitrary agent budgets or permissions. The new actor's purchase
   permissions are narrowed from the existing root.
4. **Optional deployment.** Brenner Odoo remains an opt-in local trial. The
   standard integration CI still targets the original supplier receiver; add
   clean-machine CI for the extra Odoo addon and offer-driven acceptance before
   making it the default deployment.
5. **Supplier business scope.** Supplier invoicing, stock fulfillment and bank
   reconciliation are not implemented by this trial. Its remittance record is a
   payment notice, not proof of vendor-bank settlement.
6. **Reproducibility/hosted review.** Re-run setup from a clean checkout and
   inspect the pushed branch's hosted checks before merging. This machine used
   verified local Docker-cache overrides because of image access constraints.
   Those private `/private/tmp` overrides are deliberately not tracked or needed
   by the documented normal setup; all committed image/source pins remain intact.

## Files to read first

| Area | Starting point |
| --- | --- |
| New offer workflow and local scope check | `simulation/offer_demo.py` |
| CLI mode selection | `simulation/run.py` |
| HTTP application-owned preview calls | `simulation/clients.py` |
| Caldwell preview and existing protected write | `custom_addons/portauth_odoo/models/purchase_order_line.py` |
| Brenner preview/acceptance enforcement | `brenner/receiver.py` |
| Brenner Odoo routes and storage | `custom_addons/portauth_brenner/` |
| Step release and browser server | `simulation/step_control.py`, `simulation/watch.py` |
| Browser and plain-language action messages | `simulation/dashboard.html`, `simulation/narration.py` |
| New integration-oriented contracts | `simulation/tests/test_offer_demo.py` |
| Deployment/setup for supplier Odoo | `docker-compose.brenner-odoo.yml`, `scripts/setup_brenner_odoo.sh` |

This branch also carries the earlier local commits for the supplier Odoo trial,
interactive mode and narration; they are included so the teammate gets a runnable
implementation rather than only the newest workflow patch.
