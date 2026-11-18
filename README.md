# Governed procurement agents with PortAuth

This capstone project demonstrates how business agents can perform purchasing and finance work without receiving unrestricted authority. A user issues a narrowly scoped credential in Caldwell's Odoo system, four role-specific agents carry the work through a procurement chain, and both Caldwell and its fictional supplier, Brenner, independently authorize every protected action.

The current vertical slice replenishes keyboard stock. It is deterministic, auditable, and designed to fail closed. It does not call an LLM or transfer real money.

## What the project does

- A Caldwell credential administrator creates a grant in business terms:
  - Approved vendor.
  - Maximum amount per order.
  - Maximum cumulative amount across the credential's lifetime.
  - Expiration time.
  - Business goal.
- PortAuth issues an ES256-signed JWT credential to the Coordinator.
- Authority is delegated through a signed, progressively narrower chain:
  - Coordinator → Procurement.
  - Procurement → Accounts Payable.
  - Accounts Payable → Payments.
- Each child role runs in its own internal service and holds only its own signing key and Odoo API credential.
- Caldwell Odoo and Brenner independently verify the credential chain before changing their own records.
- Odoo records authorization decisions, attempts, denials, commits, replays, and human Controller follow-up.
- A browser timeline explains what the agents are doing and why a request was permitted or denied.

The normal demonstration uses a $5,245 replacement-keyboard offer. Other scenarios prove that excessive price increases, unknown issuers, disallowed bank accounts, excessive payments, expired credentials, altered credentials, and duplicate payments are handled safely.

## Architecture

```text
Credential administrator
        |
        v
Caldwell Odoo + PortAuth issuer
        |
        v
Coordinator service --delegates--> Procurement service
        |                                  |
        |                                  +--> Caldwell purchase-order guard
        |                                  +--> Brenner order receiver
        v
Accounts Payable service --delegates--> Payments service
        |                                  |
        +--> Caldwell bill guard            +--> Caldwell payment guard
                                           +--> Brenner remittance receiver

Every protected receiver derives authorization context from its own records,
calls its own PortAuth evaluator, and persists native evidence.
```

### Security boundaries

- Agent requests carry the complete credential chain in `X-PortAuth-Chain` and a stable `Idempotency-Key`.
- Receivers derive vendor, price, amount, bill, journal, and state from trusted application records rather than trusting caller-provided authorization context.
- Delegation profiles and attenuation checks prevent children from adding permissions, raising limits, extending expiry, or dropping restrictions.
- The four hosted agent services are separate processes/containers:
  - Coordinator holds only the Coordinator signing key and Coordinator Odoo key.
  - Procurement holds only the Procurement signing key and Procurement Odoo key.
  - Accounts Payable holds only the AP signing key and AP Odoo key.
  - Payments holds only its Payments Odoo key and cannot delegate.
- Production startup fails if all four role services are not configured. Offline tests retain an explicit in-process fallback for fast fixture testing.
- The scenario/evidence control plane remains trusted and uses an administrative Odoo key for isolated test setup and evidence reads. It is not one of the four business agents.
- PortAuth errors, missing evidence, timeouts, malformed headers, and uncertain results stop downstream work.

More detail is available in [the product goal](docs/product-goal.md), [the simulation design](simulation/DESIGN.md), [the integration contract](simulation/INTEGRATION.md), and [the Odoo policy map](docs/odoo-policy-map.md).

## Repository organization

- `agents/`
  - Role-service HTTP client/server and the small procurement demo.
- `portauth_chain/`
  - ES256 signing, credential profiles, wallets, delegation, attenuation, chain transport, denial diagnostics, and test fixtures.
- `simulation/`
  - Deterministic Caldwell/Brenner workflow, eight scenarios, role modules, service providers, browser timeline, reports, and evidence verification.
- `custom_addons/portauth_odoo/`
  - Caldwell Odoo module for credential administration, purchase/bill/payment enforcement, idempotency, evidence, Controller follow-up, and scenario setup.
- `brenner/`
  - Lightweight supplier receiver with its own state and PortAuth evaluator integration.
- `custom_addons/portauth_brenner/`
  - Optional Brenner Odoo implementation for the two-Odoo demonstration.
- `docker/` and `docker-compose.yml`
  - Pinned development images for Odoo, PostgreSQL, PortAuth, OPA, Brenner, and isolated agents.
- `deploy/uat/`
  - Hosted UAT Compose, Caddy, and service configuration.
- `scripts/`
  - Setup, seeding, live verification, benchmarks, credential administration, deployment helpers, and test orchestration.
- `tests/` and `simulation/tests/`
  - Host contracts, security regressions, service-isolation tests, browser/runtime contracts, and live acceptance helpers.
- `docs/`
  - Design decisions, integration contracts, security behavior, deployment notes, and historical implementation plans.
- `.portauth/`
  - Generated private keys, API credentials, run evidence, and benchmark output. It is gitignored and must never be committed or shared wholesale.

## Requirements

- Git.
- Bash.
- Python 3.10 or newer.
- Docker Desktop or another Docker Engine with Compose v2.
- `curl` for setup and health checks.
- Approximately 8 GB of available memory is recommended for the complete local stack.
- Local ports used by the main stack include `8069`, `8181`, `3100`, `3200`, `3300`, `3400`, and `8771`–`8774`.
- On ARM systems, Docker must support emulation for the pinned `linux/amd64` OPA image.

All container images, Python dependencies, GitHub Actions, and the upstream PortAuth source revision are pinned. Development passwords and API keys in Compose are intentionally local-only and are not production credentials.

## Quick start

Run these commands from the repository root on macOS or Linux. Windows users can use the equivalent `.venv\Scripts\python.exe` interpreter and Git Bash for the shell scripts.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export PORTAUTH_PYTHON="$PWD/.venv/bin/python"

# Build, configure, seed, and start Caldwell, PortAuth, Brenner,
# and the four isolated agent services.
bash scripts/setup_integrated_stack.sh

# Load only the integration control-plane configuration and role-service
# client tokens. The runner does not need the agents' private signing keys.
source .portauth/integration.env
source .portauth/agents/client.env

# Run all eight deterministic scenarios.
python -m simulation.run --suite full --run-id local-full-$(date -u +%Y%m%dT%H%M%SZ)
```

Setup is rerunnable. It creates owner-only generated files under `.portauth/`, installs or upgrades the Caldwell module, registers issuers, seeds fictional records, rotates development credentials, and waits for service health checks.

### Run one scenario with a browser timeline

```bash
source .portauth/integration.env
source .portauth/agents/client.env
python -m simulation.run --scenario S01 --watch --pace 1
```

The command prints a local timeline URL, normally `http://127.0.0.1:8765`. Add `--step-by-step` to pause before each setup, delegation, action, and result check. The Continue button controls presentation timing only; it cannot approve a denied business action.

### Verify a saved live run

```bash
python -m scripts.verify_live_run .portauth/simulation/<run-id>
```

This independently checks signed audit records, expected action results, and Odoo business state.

### Hosted UAT

- Follow [UAT_README.md](UAT_README.md) for the current private hosted URLs, test accounts, grant values, denial cases, audit checks, and cleanup steps.
- Use fictional data only.
- Revoke disposable grants after testing.

## Scenarios

- `S01` — permitted replacement, supplier acceptance, bill, payment, and remittance.
- `S02` — 7.8% price increase denied above Procurement's 5% limit.
- `S03` — unfamiliar root issuer rejected by Brenner.
- `S04` — payment from disallowed journal `BNK2` denied.
- `S05` — $8,392 order and bill allowed, but payment denied above the $8,000 Payments limit.
- `S06` — already-expired Payments credential denied without changing the system clock.
- `S07` — altered signed credential rejected by both receivers.
- `S08` — identical payment retry returns the original result without paying twice.

Expected denials count as passing safety tests only when the recorded reason, unchanged business state, stopped downstream work, and native evidence all match the scenario contract.

## Testing

### Fast/offline checks

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s simulation/tests -v
python -m simulation.validate
python -m scripts.check_pins
```

### Native Caldwell Odoo tests

The integrated stack must be running:

```bash
bash scripts/test_odoo_module.sh
```

The script tests a disposable database copied from the development database and restores the normal Odoo service afterward.

### Live acceptance

```bash
source .portauth/integration.env
source .portauth/agents/client.env

python -m simulation.run --suite full --run-id acceptance-$(date -u +%Y%m%dT%H%M%SZ)
python -m simulation.tests.live_deny_suite --run-id deny-$(date -u +%Y%m%dT%H%M%SZ)
python -m simulation.tests.live_security_suite
```

See [simulation/README.md](simulation/README.md) for additional two-Odoo acceptance groups, provider contracts, report formats, recovery behavior, and platform-specific notes.

## Authorization performance harnesses

- Deterministic unit boundary:

  ```bash
  python -m scripts.benchmark_authorization
  ```

- Live PortAuth evaluator:

  ```bash
  # Generate an active four-link benchmark fixture locally. This command is
  # the only README workflow that loads the development signing-key bundle.
  source .portauth/keys.env
  python -m portauth_chain.fixtures \
    --root .portauth/odoo-root.jwt --out .portauth/fixtures
  python -m scripts.benchmark_live_authorization \
    --chain .portauth/fixtures/valid.json
  ```

- End-to-end isolated-agent + Odoo + PortAuth + persisted-evidence benchmark:

  ```bash
  source .portauth/integration.env
  source .portauth/agents/client.env
  python -m scripts.benchmark_odoo_authorization \
    --calls 20 --warmup 3 --output .portauth/authorization-benchmark.json
  ```

The end-to-end harness measures one credential, root plus two delegations, and the complete four-link chain. It pairs each protected preview with a trusted-record baseline. Results are environment-specific and are not production service-level objectives.

## Evaluation scorecard

Run the [evaluation-plan suite](docs/evaluation-plan.md) to produce a concise scorecard with targets, measurements, and `PASS`, `FAIL`, or `BLOCKED` results:

```bash
# Component checks; no Docker required. Live targets remain NOT RUN.
python -m scripts.evaluate --offline

# Full evaluation after setting up the integrated development stack.
source .portauth/keys.env
source .portauth/integration.env
python -m scripts.evaluate
```

Each invocation prints the path to `.portauth/evaluation/<run>/summary.md`. The full evaluation exercises ten complete buyer/vendor workflows, 25 signed attacks at both organizations, root and child revocation, 100 protected Odoo requests, and real authorization latency/concurrency. Missing services produce an incomplete report and a nonzero exit code.

## Operations

```bash
docker compose ps
docker compose logs -f portauth-engine
docker compose stop        # Preserve local volumes.
docker compose down        # Remove containers; preserve named volumes.
docker compose down -v     # Destructive: delete development database volumes.
```

Use `docker compose -f deploy/uat/docker-compose.agents.yml ps` for the isolated role services. Do not use `down -v` if local test records must be retained.

## Known limitations

- The agents are deterministic Python workflows, not independent LLMs or general-purpose autonomous agents.
- Supplier offers and inventory needs are scripted fixtures; there is no continuous inventory-monitoring loop.
- The hosted first slice performs the order/offer portion of the story; the full local scenario suite also exercises bills, payments, and remittance.
- No real bank transfer, shipment, fulfillment, or external reconciliation occurs.
- The control plane is trusted for test setup and evidence reads and retains an Odoo administrative credential. Business-agent signing keys and role API keys remain isolated from it.
- The project is a capstone prototype. Development Compose credentials, local HTTP service tokens, and single-host deployment patterns require production hardening before real use.
- Benchmarks use non-mutating authorization previews for repeatable measurements; they do not benchmark business mutation time.
- Generated evidence can contain credential chains and business identifiers. Keep `.portauth/` private.
- Some documents under `docs/superpowers/plans/` and `README_HANDOFF.md` describe historical implementation stages; this README, `UAT_README.md`, and `simulation/README.md` describe current operation.

## Credits and attribution

- [Kyndryl's AI Agent Portable Authorization project](https://github.com/kyndryl-open-source/aiagent-portable-authorization) supplies the PortAuth issuer/evaluator design and implementation. This repository builds a pinned upstream revision and carries local integration extensions; see `docker/portauth/source.sha256` and `scripts/fetch_portauth.sh`.
- [Odoo](https://www.odoo.com/) provides the buyer and optional supplier business applications.
- [Open Policy Agent](https://www.openpolicyagent.org/) and [PostgreSQL](https://www.postgresql.org/) are used by the local authorization and application stacks.
- Project architecture, integration, tests, documentation, and UAT work were created by the capstone team.
- Generative-AI coding assistants, including OpenAI Codex and Claude Code, assisted with implementation, debugging, tests, and documentation. Team members reviewed and validated AI-assisted work through automated tests and live acceptance runs.

When reusing third-party components, retain their upstream copyright and license notices. No generated credentials, private keys, API keys, or private run evidence belong in source control.
