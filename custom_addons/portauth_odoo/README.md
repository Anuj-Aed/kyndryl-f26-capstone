# PortAuth Odoo

Odoo 19 module for enforcing scoped PortAuth credentials at protected ERP operations.

Users in the "PortAuth Agent" group (`portauth_odoo.group_portauth_agent`) are AI agents. Everyone else, admins included, is treated as a human and is not affected.

An agent calling a JSON-2 endpoint (`/json/2/<model>/<method>`) with a method that is not read-only must send `X-PortAuth-Chain` (a base64url JSON array of credential JWTs, at most 32768 bytes) and `Idempotency-Key` (1 to 128 printable ASCII characters). Read-only calls need neither. Ingress checks shape only; it does not call the PortAuth engine.

A missing or malformed header is refused before the method runs: HTTP 403, `odoo.exceptions.AccessError`, message starting `PortAuth ingress: `. A method that passes can read the headers with `ingress.current()`. See [`docs/odoo-json2-hook.md`](../../docs/odoo-json2-hook.md).

`purchase.order.line.write()` now calls PortAuth before agent writes (W5.2, W5.3, W6.1). It supports one draft RFQ line, with product, explicit price, and description changes. The guard uses the authenticated account's administrator-managed `portauth_agent_id`, a two-second verifier timeout, the signed original price, and Odoo's projected tax-inclusive PO total. Denials raise `AccessError` with an audit ID and failing constraint, or an explicit unavailable/not-evaluated marker.

The guard also persists one `portauth.decision` per idempotency key and a
`portauth.attempt` for each execution or retry (W7.1–W7.5). Independent cursors
and transaction callbacks preserve rolled-back evidence, distinguish the local
decision UUID from the engine audit ID, and replay a committed result without a
second business mutation. See [`docs/evidence-log.md`](../../docs/evidence-log.md)
for the data dictionary and the authenticated native lookup helper.

The model guard also refuses an agent PO-line write through another RPC route without captured headers. Bill and payment methods still need their adapters; other model writes are not universally guarded yet. Human users are unchanged. See [`docs/odoo-po-guard.md`](../../docs/odoo-po-guard.md) for scope, setup, and live tests.

Run the module's Odoo tests (on a throwaway copy of the database):

```bash
./scripts/test_odoo_module.sh
```
