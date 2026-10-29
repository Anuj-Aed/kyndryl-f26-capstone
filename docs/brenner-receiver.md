# Brenner receiver (W9.1–W9.5)

Brenner uses the existing pinned PortAuth engine in a separate container with
its own PostgreSQL database, trust registry, evaluator ID, and signed audits.
The Python receiver calls shared `authorize()` unchanged. SQLite business writes
are private to that receiver; the engine alone cannot write supplier orders.
No Caldwell guard, shared issuer/client, or simulation implementation is changed.

## Status and security boundary

- W9.1: both HTTP endpoints implemented; real independent-engine allow/deny checks.
- W9.2: one pinned Caldwell root authority, approved delegation signers only;
  unknown-root test includes a reachable second JWKS service. Root rejection is
  a receiver allowlist decision before discovery; no engine audit is invented.
- W9.3: receiver-only mutation capability, no stub write route, per-namespace
  receipts, unique PO/line-to-namespace binding, atomic concurrent duplicates,
  unchanged business state on denial. SQLite serializes the verifier-and-write
  transaction; it is a prototype, not a high-throughput service.
- W9.4: **partial**. Brenner accepts the existing multi-audience JWT format,
  but the shared issuer API cannot issue registered multi-audience roots and
  agent-issued links lack reachable authoritative introspection. Strict revocation
  stays enabled; a complete simulation/delegated-chain success is not claimed.
- W9.5: unknown issuer, expired credential, and tampered payload rejection covered
  by actual receiver HTTP and a real PortAuth engine, with unchanged supplier
  state; offline tests also exercise denial contracts, outages, and scope errors.

See [shared-dependency handoff](brenner-shared-dependencies.md) for exact affected
files, owner responsibilities, security implications, and compatibility proposals.

Only `http://portauth-issuer:3100` with `BRENNER_ROOT_KID` can be a root at the
receiver. Approved coordinator/procurement/AP keys are registered at the engine
because PortAuth verifies every link separately; they cannot originate a root at
Brenner's business routes. Do not register the payments key as another issuer:
it signs no link in the four-credential chain. The JWKS service serves reviewed,
public-only, single-key snapshots; it does not dynamically trust an issuer URL.
Root/key rotation requires explicit trust setup and engine cache restart.

## Start the opt-in development stack

Install the existing `requirements.txt` into the project venv. Run from repo root;
on Windows use `.venv/Scripts/python.exe`, on Linux/macOS `.venv/bin/python`.

```bash
python -m brenner.setup --source .portauth/jwks
# Set BRENNER_ROOT_KID to the exact kid printed above (PowerShell: $env:BRENNER_ROOT_KID='...').
docker compose --profile brenner build brenner-engine brenner
docker compose --profile brenner up -d --no-build --wait brenner-db brenner-jwks brenner-engine brenner
python -m brenner.setup --source .portauth/jwks --register
docker compose restart brenner-engine
```

The source directory must contain reviewed public-only `buyer_issuer.json`,
`coordinator.json`, `procurement.json`, and `ap.json`. If the current issuer uses
a different active key than `.portauth/jwks/buyer_issuer.json`, explicitly approve
and snapshot that actual public key instead. Changing the root snapshot does not
make an unrelated private key legitimate or reissue any credential. `--register`
replaces only the trust registry at the fixed Brenner localhost port 3400; it
does not change Caldwell's registry. Do not run setup concurrently with business
traffic. Registration never disables introspection; new rows inherit fail-closed
engine settings. No mutable agent/issuer key files are changed.

Only added services use the `brenner` profile. Existing services keep their
configuration. New endpoints: receiver localhost:3300 and engine localhost:3400.
The supplier DB is `.portauth/brenner/state/supplier.db`, bind-mounted into the
container. Keep this directory private and writable by container user `odoo`
(UID 101 on Linux); filesystem-authorized setup helpers can mutate it, so it
must never be distributed to untrusted actors. POSIX chmod is not a Windows ACL.
The optional profile is a local development deployment, not an Internet-facing
authenticated production server.

The Brenner engine Dockerfile normalizes CRLF only in build-layer copies of the
verification script/manifest, then verifies pinned vendor source hashes. Shared
Dockerfiles and ignored vendored source are untouched.

## HTTP contract

Both routes require the existing `X-PortAuth-Chain` (base64url JSON JWT array)
and `Idempotency-Key` (1–128 printable non-whitespace ASCII characters). The
chain header is capped at 32 KiB; bodies at 16 KiB. Duplicate required headers,
unknown fields, unknown namespaces, and malformed inputs fail closed.

`POST /order/accept` body:

```json
{"namespace":"run-S01","po_ref":"PO-123","line_id":"102","offer_id":"run-S01-Q-049"}
```

`POST /remittance` adds observed references:

```json
{"namespace":"run-S01","po_ref":"PO-123","line_id":"102","offer_id":"run-S01-Q-049","payment_ref":"PAY-55","bill_ref":"BILL-103"}
```

There is no caller-supplied amount, percentage, currency, audience, presenter,
resource, verifier URL, or introspection override. The selected supplier record
provides the amount/price/baseline/quantity/company/context. Order acceptance
requires procurement and `vendor_order:submit`; remittance requires payments and
`vendor_remittance:send`. All leaf constraints, including journal for payments,
are evaluated by PortAuth. Payment observation must already exist for remittance.

Successful responses are HTTP 200; policy/local rejections are 403; unavailable
verifier/introspection or receiver failures are 503. A normal response is:

```json
{"status":"PERMIT","constraint":"","decision_id":"brenner:<local-uuid>","audit_record_id":"<actual-engine-audit-id>","outcome":"committed"}
```

Local decisions and PortAuth audit IDs are separate fields. Local validation
failures may have a local decision ID and an empty audit ID. Malformed transport
or storage failures may lack native evidence and must fail simulation acceptance,
not be relabelled expected policy denials. No response echoes chains or raw errors.

Same namespace/key/payload/credential bytes are reverified, then return the
original committed receipt without another business write. A changed request
cannot reuse a committed key. Each attempt retains its newly evaluated audit ID;
the replay receipt's original audit ID remains stable. Expired/revoked credentials
cannot use a stored success receipt to skip current verification. Rejections do
not consume a successful business receipt. A second logical acceptance/remittance
for the same supplier order is refused.

## Exact Person 1 usage

```python
from brenner.state import SupplierAdmin
from brenner.integration import vendor_request, snapshot, resolve_action, export_evidence

db = ".portauth/brenner/state/supplier.db"
admin = SupplierAdmin(db)
admin.seed({
    "namespace": binding["namespace"], "po_ref": binding["po_ref"],
    "line_id": str(binding["line_id"]), "offer_id": binding["brenner_offer_id"],
    "original_price": "50.00", "unit_price": "52.45", "quantity": 100,
    "currency": "USD", "vendor_ref": "V-VENDOR", "customer_ref": "C-CALDWELL",
})
```

Seed exactly once; existing namespaces and duplicate actual PO/line bindings are
refused. Use the selected negative offer's real supplier price (e.g. 53.90) rather
than the approved quote price. No Odoo amendment is required to seed or map it.
Set `binding['brenner_offer_id']` to the run-qualified supplier offer reference.

In the bridge, return `vendor_request(action, binding, proposal, chain)` unchanged.
It returns JSON only; existing `LiveBackend` attaches the exact chain and key
headers. `proposal` and `chain` are not used to invent authoritative business values.

After native Caldwell evidence proves payment committed, set
`binding['brenner_payment_ref']` and `binding['brenner_bill_ref']` to actual refs,
then call:

```python
admin.record_payment(binding["namespace"], binding["brenner_payment_ref"],
                     binding["brenner_bill_ref"], "5245.00", "USD", "BNK1")
```

This is an administrative observation from trusted accounting state, not a
business HTTP endpoint. Do not call it after merely receiving an allow verdict.
It cannot replace an existing payment with different data, and validates its
amount/currency against the accepted supplier order.

Compose `snapshot(db, binding)`'s four supplier fields with **real** Caldwell
fields to implement the full simulation snapshot; this helper does not fabricate
Odoo counts, bill state, residual, or payment totals. For supplier action resolution,
call `resolve_action(db, action, binding, key, http_status, body)`. It reads stored
evidence, checks the action, and checks supplied response fields for disagreement.

`export_evidence(db, binding, audit_fetch=...)` supplies normalized Brenner
decisions, local attempts, and original engine exports fetched by the callback
from Brenner's `/audit/records/<id>`. The callback must raise on failure; use
`/audit/verify/<id>` where signed-evidence verification is required. Without a
callback the export explicitly reports `engine_exports_complete=False`; it is
not a complete W8 export. Merge only the supplier portion into Person 1's evidence
pipeline. Native engine exports can contain credentials; keep them private.

Local CLI equivalents read JSON from stdin: `python -m brenner.admin seed`,
`observe-payment`, `snapshot`, or `evidence`, with optional `--db <path>`.

## Verification and limitations

```bash
python -B -m unittest tests.test_brenner tests.test_brenner_http tests.test_brenner_setup -v
# Requires real Brenner stack + unchanged Caldwell issuer on localhost:3100:
python -B -m brenner.live_check --configure-root-from-issuer
# Optional second run against Docker receiver (correct BRENNER_ROOT_KID required):
python -B -m brenner.live_check --configure-root-from-issuer --deployed
```

The live command explicitly pins the current local Caldwell issuer key into
Brenner's root snapshot/registry. It uses fresh test credentials via the existing
single-audience issuer API and revokes only its own newly issued test credential.
It creates a temporary receiver database and serves real receiver HTTP backed by
the real isolated engine. It checks both endpoints, valid acceptance, unknown
issuer with reachable public JWKS, expiry, tampered payload, wrong audience,
wrong presenter, permission denial, and revocation. Denials compare supplier
state before and after; they never create a new order/remittance. Results are
stored privately at `.portauth/brenner/live-results.json` without JWTs or keys.

Offline tests use injected verifier outcomes and mock HTTP responses; those test
enforcement contracts, not cryptographic verification. Concurrent duplicates and
direct bypass tests are offline receiver tests. The same registered delegated
chain at both companies, child revocation, full simulation, and Odoo bill/payment
integration remain explicitly unverified pending the documented shared work.

Recorded validation on 2026-10-28: 24 focused tests passed; all 54 existing
simulation tests passed. The full Python suite's existing codec LF/CRLF mismatch
remains unrelated to W9: 164 tests ran, with 162 passing, one skipped, and that
one failure. Nine live cases also passed against the actual Docker
receiver and separate PortAuth engine. All eight returned engine audit records
were checked through `/audit/verify/<id>` and reported `verified=true` and
`match=true`; the unknown-root rejection correctly has local evidence only.
See [sanitized validation results](brenner-validation.json) for actual audit IDs,
verdicts, and persisted counts. No tokens, keys, or fabricated audit IDs are saved
in that document. The optional `--deployed` run retains its isolated namespace in
the mounted supplier DB; the default run uses and removes a temporary DB.
