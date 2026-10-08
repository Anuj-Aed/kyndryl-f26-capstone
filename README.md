# Agentic Procurement at Scale

This repository contains the first full-environment evolutionary prototype for procurement authorization. It assembles Odoo Community 19, PostgreSQL, the PortAuth issuer and engine, and the OPA sidecar in one local Docker Compose stack. It seeds a small procurement scenario in Odoo and demonstrates the live PortAuth decision flow through the CLI.

The current increment seeds and verifies Odoo purchase-order data, but the Odoo purchase-order operation is not yet wired to call PortAuth. The live authorization demonstration updates the CLI's in-memory sample order. An LLM, email parser, vendor service, frontend, and Odoo-side PortAuth enforcement remain later increments.

## Prerequisites

- Docker Desktop with Docker Compose v2
- Git, `curl`, and Python 3.10+
- Ports `8069`, `8181`, `3100`, and `3200` available on localhost

No Python package installation is required for this repository. Docker downloads the pinned Odoo, PostgreSQL, OPA, and Node base images. On ARM hosts, the pinned OPA image is `linux/amd64` and Docker Desktop must provide emulation.

## One-command environment setup

From the repository root:

```bash
./scripts/setup_environment.sh
```

The setup script:

1. Fetches and verifies PortAuth commit `53328ce3a28e958316da378c9d97dbccdb974234`.
2. Builds the issuer and engine from source whose contents are checked against the tracked SHA-256 manifest.
3. Starts all six services and waits for healthy status.
4. Installs or upgrades the `portauth_odoo` module in the `portauth_test` database.
5. Seeds the vendor, products, supplier prices, draft purchase order `PO-1001`, and its standard-keyboard line.
6. Issues a fresh local credential allowing `purchase_order:substitute` with `proposedPrice <= 100`.

The setup is repeatable and does not delete volumes. Module upgrades restore the canonical demo records without creating duplicates. The credential is stored in the ignored `.portauth/demo-credential.jwt` file with mode `600` and expires according to PortAuth's configured TTL (24 hours by default). Rerun setup to issue a fresh credential.

## Full smoke test

```bash
./scripts/smoke_test_environment.sh
```

The smoke test verifies all six Compose services, their health endpoints, the mounted OPA policy evaluation, the Odoo seed records and duplicate checks, the four Python unit tests, and live PortAuth authorization:

- `$80` substitution: PortAuth returns `allow`; the CLI exits `0` and updates its sample order.
- `$120` substitution: PortAuth returns HTTP `200` with `decision: deny`; the CLI exits `1` and leaves its sample order unchanged.

The denial is evaluated by PortAuth's `/evaluate` endpoint. The CLI does not replace PortAuth with a local price comparison.

## Manual CLI demonstration

After setup, run:

```bash
python3 -m agents.procurement_demo "Ergonomic keyboard" 80
python3 -m agents.procurement_demo "Premium keyboard" 120
```

The first command prints `APPROVED` and an updated order. The second prints `BLOCKED` and the original order. A failed credential verification, unavailable engine, malformed response, or missing decision also fails closed.

## Tests and upstream validation

Repository unit tests:

```bash
python3 -m unittest discover -s tests -v
```

The pinned PortAuth commit was validated independently before integration: engine tests passed **114/114**, issuer tests passed **3/3**, and the official PortAuth Compose smoke flow passed **20/20**. The upstream lockfiles currently report six production dependency advisories (one critical, one high, and four moderate) during `npm ci`; this is recorded as an upstream development-stack risk and has not been silently changed.

## Service operations

```bash
docker compose ps
docker compose logs -f portauth-engine
docker compose logs -f odoo
```

Stop the stack while preserving local data:

```bash
docker compose stop
```

For a deliberate clean reset that permanently removes the local Odoo and PortAuth database volumes:

```bash
docker compose down -v
```

Run setup again after a reset. The reset command is destructive and is not used by the normal setup path.

## Pinned environment

The exact PortAuth source revision and immutable image references are maintained in [docker-compose.yml](/Users/anujaedavelli/kyndryl-f26-capstone/docker-compose.yml) and [scripts/fetch_portauth.sh](/Users/anujaedavelli/kyndryl-f26-capstone/scripts/fetch_portauth.sh). The PortAuth source-integrity manifest is [docker/portauth/source.sha256](/Users/anujaedavelli/kyndryl-f26-capstone/docker/portauth/source.sha256).

All host-published services bind to localhost only. The Compose credentials and signing keys are development-only values and must not be used beyond a local laptop.

## Assignment handoff checklist

Group repository URL: <https://github.com/Anuj-Aed/kyndryl-f26-capstone>

After the group reviews the final prototype:

1. Commit and push the full-environment implementation.
2. Move or recreate the required `software-prototype` tag on the final submitted commit only if the instructor permits replacing the existing submission tag.
3. Create `GroupName_SoftwarePrototype.pdf` containing the group repository URL.
4. Confirm whether the grading folder is **Project Documentation** or **Project Management**, because the assignment wording names both.
5. Upload the PDF to the confirmed Teams folder before the Canvas deadline.
