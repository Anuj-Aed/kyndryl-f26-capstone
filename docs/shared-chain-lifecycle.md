# Shared credential and receiver integration

Implemented October 29, 2026. This supplements the team integration contract;
role scripts, business routes, chain headers, and existing result schemas remain
as specified there.

## Issuance and registration

The real issuer's authenticated `POST /credentials/issue` accepts either the
existing audience string or a nonempty list of distinct strings. The simulation
requests both actual evaluator IDs:

```json
["http://portauth-engine:3200", "http://brenner-engine:3200"]
```

The issuer signs that array and persists it as JSON in its existing audience
TEXT column. It remains a real issued root with the issuer's signing key,
actual PO/line/original-price/currency constraints, expiry and revocation row.
Every child preserves those audiences.

`Wallet` and `Delegator` still mint locally. The live role handoff then explicitly
calls the Vendor provider's `register_chain(chain)`, which calls authenticated
`POST /credentials/delegations/register` with `{"credentials": [root, ...]}`.
Only the issuer administrator credential can register or revoke. Runtime Odoo
role API keys never authorize these setup operations.

Registration verifies the real root signature and persisted claims, every child
signature against approved public coordinator/procurement/AP keys, continuity,
subjects, audiences and expiry. It stores immutable credential IDs bound to
SHA-256 hashes of exact JWT bytes. Repeating identical registration is safe;
changed bytes or an already revoked ID are refused. Registration tracks
revocation state; it does not authorize a business action or replace the
receiver's full attenuation and policy verification.

The new table is installed through `090-capstone-delegations.sql`. The
administrator can revoke a child using `POST /credentials/delegations/revoke`
with `{"credentialId": "..."}`. Existing root revocation remains unchanged.

## Independent receiver checks

Each engine's trusted issuer metadata maps the three delegated signer identities
to `http://portauth-issuer:3100/credentials/delegations/<encoded-issuer>/introspect`.
This administrator-controlled URL overrides any caller introspection hint.
Introspection receives the credential ID and exact JWT hash. A child is active
only if its stored token and issuer match, it and every ancestor remain valid
and unrevoked, and its real issued root remains active.

Both engines require Caldwell's root issuer, reject unknown issuers before
network key discovery, and run with Tier 1 failure mode `closed`. Only
`active=true` and `revoked=false` confirms active status. Missing/malformed JSON,
unavailable lookup, unknown IDs and revoked tokens cannot permit an action.
The supplier reports registry outages as HTTP 503 infrastructure errors;
ordinary policy refusals remain HTTP 403. Odoo retains the signed engine denial
and refusal reason in its native attempt/decision evidence.

Brenner pins a public snapshot of the **actual issuer's** JWKS plus the approved
agent public keys in its own trust registry. It has a separate verifier and
PostgreSQL database. The same root+d1 bytes reach PO amendment and order
acceptance; the same root+d1+d2+d3 bytes reach payment and remittance.

## Setup, payment observations and evidence

`simulation.vendor_provider` composes the supplier helpers through authenticated
`/admin/seed`, `/admin/payment`, `/admin/snapshot`, and `/admin/evidence` routes.
These routes cannot set accepted/remitted state. Only verified business routes
can perform those mutations. Supplier state uses a named Docker volume so its
container UID does not depend on host directory ownership.

Before remittance, the Vendor adapter calls Odoo's administrator-only
`portauth.finance.scenario.observed_payment(namespace)`. That read requires a
posted, fully reconciled bill, exactly one actual payment, a committed native
Payments decision for that bill, and an atomic business receipt. It returns
actual payment/bill IDs, amount, currency and journal. These exact observations
are registered with Brenner; forecasts and permits cannot supply payment IDs.

Native evidence stays namespace-, action-, receiver- and key-scoped. The adapter
correlates HTTP results with native decisions and original engine audit records.
`verify_live_run` independently rereads signed engine audits and actual Odoo bill
state. Runtime credentials, chains and private exports are excluded from CI
artifacts; only public summary Markdown and result CSVs are uploaded.

## Build and acceptance

Tracked extensions live under `docker/portauth/extensions/`. Docker verifies the
unchanged upstream source hash manifest first, then applies exact-anchor
transformations that fail if the pinned source changes. Ignored vendor source
is never edited to bypass integrity checks. Health endpoints expose the source
revision, extension version, actual audience and strict revocation configuration.

Use `bash scripts/setup_integrated_stack.sh`, then source `.portauth/keys.env`
and `.portauth/integration.env`. Run the allow, full simulation, denial and
security commands in [simulation README](../simulation/README.md).
The security suite is for an isolated development stack: it deliberately changes
trusted introspection metadata and stops the issuer briefly, restoring both in
`finally` blocks. It uses real verifiers, real business routes, real state reads,
and independently verified signed denial audits.
