# Local Brenner Odoo trial

This opt-in branch replaces supplier storage with real Odoo sales orders and
remittance notifications. Caldwell stays on port 8069. The original supplier
receiver stays on 3300; the new supplier Odoo is on 8070. Both supplier options
use the separate Brenner PortAuth engine on 3400; Caldwell still uses 3200.

## Design

`portauth_brenner` is a separate Odoo addon, installed only in the supplier's
`brenner_trial` database on its own PostgreSQL service/volumes. It depends on
Sales and RPC, not the Caldwell procurement addon. The existing `/order/accept`,
`/remittance`, and authenticated setup/evidence contracts are preserved.

The existing Brenner receiver still validates input, derives trusted context,
verifies the portable chain through Brenner's PortAuth engine, and handles
idempotency. Its storage interface supports the original SQLite implementation
and the new Odoo repository. Authorization policy is not copied into another
verifier. The Odoo repository confirms a real `sale.order` only after a permit;
remittance creates a native `brenner.remittance` linked to that sales order and
an actual observed Caldwell payment reference.

Snapshots read real sales-order state/totals and remittance rows. Exports retain
native attempts, original engine audits, and Odoo order/remittance IDs. An order
confirmation/remittance and its receipt share one Odoo transaction. Scenario
row locks serialize duplicate submissions. Transient database errors propagate
to Odoo's retry mechanism; the original HTTP body/key is retained.

Managed orders/lines cannot be confirmed, edited, reassigned or deleted through
direct Odoo RPC, even by supplying a fake authorization context flag. A private
server ContextVar scope is created only by the verified mutation path. Native
remittances require that scope too. Public business routes operate as a bounded
server service; they expose no caller-selected model/method or business-record
writes outside that path. Setup routes use an administrator bearer secret and
cannot confirm orders or create remittances.

The addon includes supplier scenario, attempt and remittance menus. It implements
supplier order acceptance and remittance notification. Supplier invoicing, stock
fulfillment, reconciliation of a vendor bank receipt, and a general agent/policy
administration UI are not added by this local trial.

## Start after the ordinary integrated stack

Use a virtual environment with `requirements.txt` installed. From this branch's
repository root:

```bash
source .venv/bin/activate
source .portauth/keys.env
source .portauth/integration.env

# Default for the regular main stack; change this if its Compose project differs.
export PORTAUTH_SHARED_NETWORK=kyndryl-f26-capstone_default
bash scripts/setup_brenner_odoo.sh
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070
python -m simulation.run --suite full --watch --pace 1
```

The setup builds a pinned Odoo image with the existing pinned JWT dependencies,
initializes/upgrades the supplier database, configures the company, and starts
its UI. The initial local administrator login is generated privately at
`.portauth/brenner-odoo-login.json` (0600, gitignored). Open
http://127.0.0.1:8070 and use that login; never commit or share this file.
The original root/delegation keys and supplier public trust snapshots are reused.

For this chat's already-running review environment, the shared network is
`kyndryl-cross-company-completion_default`. The trial's Compose project is
`kyndryl-brenner-odoo-trial`. It does not stop or delete Caldwell services/data.

The local Docker daemon needed an immutable-cache override for the Odoo base:
a temporary Dockerfile used a local tag whose image ID was checked against the
tracked Odoo pin. No tracked pins were changed. The optional
`BRENNER_ODOO_COMPOSE_OVERRIDE` accepts that local override; a fresh online
machine uses the tracked Dockerfile normally.

## Verification and results

```bash
# Existing offline contracts and receiver behavior.
python -m unittest discover -s tests
python -m unittest discover -s simulation/tests
python -m scripts.check_pins

# Native Odoo web-RPC bypasses plus ten real concurrent requests.
python -m simulation.tests.live_brenner_odoo

# Fresh unique run ID; source the environment and select port 8070 first.
run_id="two-odoo-$(date -u +%Y%m%dT%H%M%SZ)"
python -m simulation.run --suite full --run-id "$run_id"
python -m scripts.verify_live_run ".portauth/simulation/$run_id"
```

Local checks on October 29, 2026:

- 274 existing host tests and 151 simulation contracts passed.
- All 12 new supplier addon tests passed, covering permit/deny/outage, direct model/RPC bypass,
  context defaults, rollback, native remittance replay, duplicate resources,
  invalid capabilities and revocation after an earlier permit.
- All eight scenarios passed with Caldwell Odoo and Brenner Odoo, with independent
  signed-engine-audit/Caldwell-state verification.
- Independent PostgreSQL inspection confirmed S01/S08 each have a confirmed
  $5,245 sales order and one remittance; S02/S03/S07 stay draft; S04/S05/S06 have
  accepted orders and no remittances after the payment refusals.
- Real native Odoo RPC confirmation/state-write/detach attempts were rejected.
  Ten concurrent signed HTTP submissions produced one confirmed sales order,
  one stable receipt ID and ten native attempts.

## Stop or switch back

```bash
# Leave trial data intact while stopping only the extra Odoo services.
docker compose -p kyndryl-brenner-odoo-trial \
  -f docker-compose.brenner-odoo.yml stop

# Original receiver remains available.
export PORTAUTH_BRENNER_URL=http://127.0.0.1:3300
```

This is a locally tested prototype branch. It has not been published, merged or
validated by hosted CI. Review these changes and add clean-machine CI acceptance
before replacing the default supplier deployment.
