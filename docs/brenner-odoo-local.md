# Symmetric Caldwell and Brenner deployment

Caldwell and Brenner are independent companies running the same application.
Both deploy the `portauth-odoo:local` container image and install the
`portauth_odoo` addon. There is no Brenner-specific application runtime or Odoo
addon.

The deployments differ only in company-owned state and configuration:

- Caldwell uses its own Odoo and PostgreSQL services, PortAuth evaluator,
  credentials, and business records.
- Brenner uses a separate Odoo and PostgreSQL deployment, a separate PortAuth
  evaluator, credentials, and business records.
- Each company independently verifies portable authorization chains and stores
  its own native audit evidence before changing its records.
- Buyer and supplier routes live in the shared addon. A deployment exercises
  the routes appropriate to its role in a transaction; the underlying software
  is still identical.

The supplier deployment is defined in `docker-compose.brenner-odoo.yml`. Its
service names retain the fictional company name so operators can distinguish
the two deployments, not because it runs different code. The supplier UI and
HTTP routes are available at `http://127.0.0.1:8070`; Caldwell is available at
`http://127.0.0.1:8069`.

## Setup

The normal integrated setup builds the shared image once, starts both company
deployments, installs or upgrades the shared addon in both databases, and starts
the isolated agent services:

```bash
source .venv/bin/activate
bash scripts/setup_integrated_stack.sh
source .portauth/integration.env
source .portauth/agents/client.env
```

`scripts/setup_brenner_odoo.sh` is the lower-level supplier setup helper. It
expects the shared image and main PortAuth network to exist; it does not build a
company-specific image. The generated local administrator login is written to
`.portauth/brenner-odoo-login.json` with owner-only permissions.

## Verification

Run the host and simulation contracts, the native addon tests, and a live
eight-scenario walkthrough:

```bash
python -m unittest discover -s tests
python -m unittest discover -s simulation/tests
python -m scripts.check_pins
bash scripts/test_odoo_module.sh
python -m simulation.tests.live_brenner_odoo

run_id="symmetric-$(date -u +%Y%m%dT%H%M%SZ)"
python -m simulation.run --suite full --run-id "$run_id"
python -m scripts.verify_live_run ".portauth/simulation/$run_id"
```

The historical name `live_brenner_odoo` identifies the supplier-side acceptance
suite. It does not imply a separate implementation.

## Operations

The supplier deployment uses the Compose project
`kyndryl-brenner-odoo-trial` for compatibility with existing local volumes and
automation:

```bash
docker compose -p kyndryl-brenner-odoo-trial \
  -f docker-compose.brenner-odoo.yml ps
```

Changing a company name or adding another company should require deployment
configuration and company data, not a fork of the addon or receiver logic.
