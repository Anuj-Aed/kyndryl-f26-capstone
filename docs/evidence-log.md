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
| `idempotency_key` | Caller key unique per trusted presenter in this Odoo database. |
| `presenter_id` | Administrator-managed identity of the authenticated agent. |
| `operation`, `resource` | Server-derived protected action and resource. |
| `request_fingerprint` | SHA-256 over presenter, operation, resource, stable requested inputs, and exact chain; excludes mutable payment state. |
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
| `engine_audit_id`, `engine_response_json` | This attempt's actual engine audit and response, retained across retries. |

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

A transaction-scoped PostgreSQL advisory lock serializes each presenter/key. A
concurrent owner is refused before business mutation. After rollback, a new
attempt rebuilds trusted state and asks the engine again, checking current
expiry and revocation. Each attempt retains its own engine response/audit ID.
A completed repeat returns the original committed result/audit correlation and
adds a `replayed` attempt without another business mutation.

`portauth.receipt` stores the decision/attempt IDs and JSON business result on
the **business cursor**. The receipt commits or rolls back atomically with the
mutation. Its IDs are plain integers, deliberately avoiding cross-cursor FK
checks against evidence invisible to Odoo's older repeatable-read snapshot.
Only auditors can read receipts over ORM; runtime agents have no receipt ACL.
Commit callbacks project the receipt into the durable evidence record. A later
request can recover that projection if the worker died after COMMIT. If the
worker died before COMMIT, its transaction lock releases; the next owner finds
no committed receipt, marks the abandoned attempt rolled back and reauthorizes.

Finance calls `guard.execute_authorized` **before** checking paid/draft state.
Its server-local execution scope requires exactly one `require_authorized`
call, then records the callback's result atomically. The PO adapter uses the
same lifecycle through `require_authorized` and `remember_result`. No request
context flag can open the authorization scope. A missing gate fails closed.

The native result includes `receiver` and `idempotency_key`. A logical payment
can remain `committed` while its latest actual attempt is `replayed`; the bridge
accepts this exact combination and preserves both facts.

The bundled `simulation.evidence_provider` calls administrator-only,
read-only `evidence_preflight` and `scenario_evidence` methods. Exports/counts
are scoped to the actual scenario's resource IDs and trusted stage principals.
Raw chains, engine responses and all attempt correlations stay in private
exports. Agent lookup always filters by the authenticated presenter; auditors
use the namespace API when a key exists under multiple presenters.
