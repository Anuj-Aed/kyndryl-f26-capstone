# Guarded purchase-order line writes (W5.2, W5.3, W6.1)

`portauth_odoo` now calls PortAuth before an agent writes a PO line. Human users
retain normal Odoo behavior. Bill posting and payment registration still have
ingress parsing only; their method adapters are W6.2 and W6.3.

## Call path

`JSON-2 ingress → purchase.order.line.write → Odoo guard → shared authorize() → PortAuth`

On explicit allowance, the model invokes Odoo's normal write method. On any
other result it raises `AccessError`, which JSON-2 returns as HTTP 403. This
includes HTTP 200 responses whose decision is `deny`.

The model guard also catches a line update nested inside `purchase.order.write`.
That route accepts exactly one update command for an existing line belonging to
the order, with no other parent fields. Mixed commands could otherwise append
an unverified line after the authorized edit and invalidate its total.
An agent reaching the protected method through another RPC route, or without
captured ingress headers, is refused. Other models/methods are not a universal
PortAuth boundary yet; agent access rights remain part of W1.4/W6.4.

## Trusted inputs

- Administrators configure `res.users.portauth_agent_id`; the guard uses it as
  PortAuth's presenter, and agent users cannot modify it. Only the read of this
  configuration uses `sudo()`. Business records retain Odoo access checks.
- Engine location is server-side `PORTAUTH_ENGINE_URL`, default
  `http://portauth-engine:3200`. Requests cannot override it.
- Vendor reference, PO/line identifiers, currency, product attributes, quantities,
  discounts, and taxes come from actual Odoo records.
- The demo agent has Purchase User permissions, which do not permit contact
  writes. A regression test checks that it cannot rewrite the vendor reference.
  Provisioning broader agent roles and other model write permissions remains
  the W1.4/W6.4 access-rights work.
- Proposed unit price and product are validated input to the requested change.
- The original price comes from the required exact baseline constraint in the
  root credential, with matching bindings required in the leaf. Payload parsing
  is bounded and rejects duplicate or missing bindings. Parsing supplies only
  an untrusted candidate; the complete original chain is then verified by
  PortAuth before anything is written. The adapter does not verify JWTs locally.

The percentage is `100 * (proposed_price / original_price - 1)`, computed with
Decimal arithmetic. The original price remains the same across requests: three
successive +2% amendments produce +2%, +4.04%, and +6.1208% relative to it.

The projected amount is the tax-inclusive PO total, calculated with the same
tax helpers used by the pinned Odoo version. It includes other PO lines,
discounts, taxes, and currency rounding. Guarded edits lock the order and its
lines in a fixed order. After the normal write/recomputation, a consistency
check compares the persisted values to the authorized candidate. A mismatch
raises `AccessError` inside a savepoint and rolls back the line change.

## Supported edits

Agent writes currently support one existing, ordinary line in a draft RFQ.
Allowed fields are `price_unit`, `product_id`, and `name`. A product change
requires an explicit price and the same unit of measure. Batch writes, display
or down-payment lines, non-draft orders, non-purchasable products, and changes
to quantities, discounts, taxes, or units are refused. Parent writes containing
line commands must use the single-line form above. Other parent methods and
metadata-only writes retain normal Odoo access controls pending W1.4/W6.4.

Product attributes are sent as `substituteAttributes`, read from the selected
variant. Current credentials contain no attribute-quality thresholds; none are
invented or claimed by this adapter.

## Timeout and diagnostics

The Odoo guard sets `timeout=2.0` on the shared HTTP client and does not retry.
This is a socket/transport timeout, not a guaranteed absolute deadline over DNS,
connect, and every read. Timeout and connection refusal both raise `AccessError`.

Typical denial:

```text
PortAuth denied purchase_order:write_line; decision_id=<audit-id>; reason=constraint_failed; constraint=priceIncreasePct; expected=lte 5; actual=7.8
```

Both ordinary and stateful failed-constraint results are supported. Verification
failures report a reason such as `signature_invalid` and `constraint=not_evaluated`.
An outage or local input rejection has `decision_id=unavailable`; no engine audit
ID is fabricated. Messages are bounded, single-line, and exclude raw credentials
and complete engine messages/responses.

The distinction matters for the W5.3 acceptance wording: every engine denial
includes its returned audit ID, every evaluated constraint denial identifies the
constraint, and failures before evaluation explicitly mark those values absent.
Persistent local decision records and retry/deduplication guarantees remain WBS 7.

## Development setup and smoke test

Start/upgrade the normal environment and install Python requirements first:

```bash
./scripts/setup_environment.sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
bash scripts/setup_guard_demo.sh
source .portauth/keys.env
.venv/bin/python -m scripts.live_guard_smoke
```

Setup configures the procurement demo user and generates a fresh API key for
that user, revoking only its previous key named `PortAuth guarded smoke`.
It adds five deterministic attributes to each demo product, exports the actual
seeded record identifiers/price/currency, and issues a matching root. It also
starts the optional `guard-demo` public JWKS service and registers the agents
with the development engine. Private signing keys stay in the gitignored
environment file; public JWKS are the only files mounted in that service.
Setup waits for the public JWKS endpoint to become healthy before registration
and the first signed-chain evaluation.

Generated `.portauth/odoo-scenario.json` contains the demo API key and is written
with owner-only permissions. The root is `.portauth/odoo-root.jwt`. Do not commit
either file. Re-running setup rotates the demo API key and issues a new root
from the line's current price; do this only to start a new authorization scenario,
not between amendments of the same scenario. Existing agent signing keys are
reused. Restart the engine after intentionally rotating them to clear its JWKS
cache.

The smoke test performs real signed-chain JSON-2 writes: 4.9% allow, 7.8% deny,
sequential +2% amendments, wrong PO/line/vendor/currency, over-cap total, wrong
presenter, expiry, tampered signature, and product substitution. Successful
completion restores the initial product and price. A failed run can leave an
earlier permitted edit in place; use only the development scenario.

To additionally stop/restart the development verifier and test outage/recovery:

```bash
.venv/bin/python -m scripts.live_guard_smoke --exercise-outage
```

This option always attempts to restart the Compose engine in a `finally` block.
The scripts honor `COMPOSE_FILE`/`COMPOSE_PROJECT_NAME`, `PORTAUTH_PYTHON`,
`PORTAUTH_ODOO_DATABASE`, `PORTAUTH_ODOO_URL`, `PORTAUTH_ISSUER_URL`, and
`PORTAUTH_ENGINE_URL` for an isolated test stack. This branch supplies only the
PO demo prerequisites; full W1.4 seed completion remains separate.

## Automated validation

```bash
.venv/bin/python -m unittest discover -s tests -v
./scripts/test_odoo_module.sh
```

The Odoo suite covers transport refusal and a real stalled HTTP response, trusted
identity, amount calculations, permitted/denied writes, accumulated increases,
product attributes, unsupported inputs, nested writes, recomputation rollback,
human regression, and web-client/legacy JSON-RPC bypass rejection. Python tests
exercise all existing deny-fixture categories and all six constraint-result
types in the formatter, plus malformed bindings and numeric edge cases.

`.github/workflows/guard.yml` runs the pinned stack setup, existing full smoke
suite, and signed-chain guard smoke with verifier outage on pull requests and
pushes to main. No GitHub secrets are required: all credentials are ephemeral
development credentials. CI execution requires the branch to be pushed.
