# Odoo evidence and idempotency (W7.1–W7.5)

The Odoo guard records authorization evidence independently from the protected
business transaction. It does not replace PortAuth verification: the engine is
still the only source of permit/deny decisions, and its `auditRecordId` remains
separate from Odoo's local decision ID.

## Data dictionary

### `portauth.decision`

| Field | Meaning |
| --- | --- |
| `name` | Odoo-local UUID for the logical decision. |
| `idempotency_key` | Unique caller key; one row per logical action. |
| `presenter_id` | Administrator-managed identity of the authenticated agent. |
| `operation`, `resource` | Server-derived protected action and resource. |
| `request_fingerprint` | SHA-256 over presenter, operation, resource, context, and exact chain; prevents changed-payload key reuse. |
| `chain_json` | Exact submitted credential chain for native evidence. |
| `issuers_json`, `permissions_json` | Unverified claim extraction for evidence presentation only; never used to authorize. |
| `context_json` | Exact server-derived authorization context. |
| `verdict` | `pending`, `permit`, `deny`, or `error`. |
| `failing_constraint` | Engine constraint field or verification reason for a denial/error. |
| `engine_audit_id` | PortAuth `auditRecordId`; never replaced by the local ID. |
| `engine_response_json` | Native engine decision body. |
| `final_outcome` | `pending`, `committed`, `rolled_back`, `denied`, or `error`. |
| `business_result_json` | Adapter return value retained for a committed replay. |
| `attempt_ids` | Ordered executions/retries for this logical decision. |

### `portauth.attempt`

| Field | Meaning |
| --- | --- |
| `decision_id` | Owning local decision. |
| `request_id` | Unique UUID for this execution. |
| `attempt_number` | Monotonic number within the decision. |
| `outcome` | `pending`, `committed`, `rolled_back`, `denied`, `error`, or `replayed`. |
| `started_at`, `finished_at` | Native attempt lifecycle timestamps. |
| `detail` | Bounded non-secret failure/reuse category. |

### `portauth.trusted_issuer`

| Field | Meaning |
| --- | --- |
| `name` | Administrative label. |
| `issuer_id` | Unique credential issuer identifier. |
| `jwks_uri` | Configured public-key discovery endpoint. |
| `public_key_json` | Optional pinned public JWK; never a private key. |
| `active` | Whether the trust record is enabled. |

Only system users have generic model access. A runtime agent can call the
public, read-only `portauth.decision.lookup_native(idempotency_key)` helper; it
returns a row only when the authenticated user's `portauth_agent_id` matches
the recorded presenter. The returned shape is ready for
`simulation.wbs_bridge.resolve_action`: `status`, `constraint`, local
`decision_id`, engine `audit_record_id`, `outcome`, and ordered attempts.

## Transaction and retry behavior

The initial decision, engine result, and attempt updates use short cursors that
are independent of the business cursor. The business cursor registers both
`postcommit` and `postrollback` callbacks. Consequently a permitted action that
later fails still retains its decision and records `rolled_back`; a successful
request records `committed` before returning from the request transaction.

An Odoo serialization retry reuses the permit already tied to the same exact
request and appends another attempt. It does not create another decision or
ask the engine for a different decision. A committed repeat returns the stored
adapter result and the adapter skips the business mutation. A simultaneous
request while the owner is still pending fails closed as
`idempotency_in_progress`. Reusing a key with any changed presenter, chain,
operation, resource, or context fails closed as `idempotency_key_reused`.

The PO adapter is wired to this lifecycle. The bill-post and payment-register
owners must call the same `guard.require_authorized()` and
`guard.remember_result()` pair so the payment wizard's repeated key returns its
original committed result without creating a second payment.
