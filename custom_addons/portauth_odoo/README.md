# PortAuth Odoo

Odoo 19 module for enforcing scoped PortAuth credentials at protected ERP operations.

Users in the "PortAuth Agent" group (`portauth_odoo.group_portauth_agent`) are AI agents. Everyone else, admins included, is treated as a human and is not affected.

An agent calling a JSON-2 endpoint (`/json/2/<model>/<method>`) with a method that is not read-only must send `X-PortAuth-Chain` (a base64url JSON array of credential JWTs, at most 32768 bytes) and `Idempotency-Key` (1 to 128 printable ASCII characters). Read-only calls need neither. Ingress checks shape only; it does not call the PortAuth engine.

A missing or malformed header is refused before the method runs: HTTP 403, `odoo.exceptions.AccessError`, message starting `PortAuth ingress: `. A method that passes can read the headers with `ingress.current()`. See [`docs/odoo-json2-hook.md`](../../docs/odoo-json2-hook.md).

Known gap: only the JSON-2 route is guarded. An agent with an API key or a password can still write through `/jsonrpc`, `/xmlrpc/2/object` and `/web/dataset/call_kw` without a chain. The protected-method adapters (WBS 6) deny when `ingress.current()` is `None`, and refusing agents on the other routes is a follow-up.

Run the module's Odoo tests (on a throwaway copy of the database):

```bash
./scripts/test_odoo_module.sh
```
