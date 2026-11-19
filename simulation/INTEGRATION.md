# Completed-WBS bridge contract

Set `PORTAUTH_SIMULATION_BRIDGE` to an importable Python module implementing
the six functions below alongside the completed WBS features. The bridge maps
seed/lifecycle, state-read, native evidence, and vendor payload interfaces
whose schemas the WBS does not specify. Do not implement authorization or
predicted business outcomes in this adapter. The runtime HTTP client and role
workflows are implemented. The bundled composition is `simulation.wbs_bridge`;
[PROVIDERS.md](PROVIDERS.md) defines its configurable Finance/Evidence/Vendor
helper interfaces. Those live provider implementations and Finance's exact-bill
profile extension remain component dependencies; the bridge fails preflight
until they are available. See the governing
[version 1.1 contract](../docs/kyndryl-integration-contracts-v1.md).

## `preflight() -> dict`

Check installed guards/models, receiver reachability and trust, seed access,
role identities/rights, and issuance/export capabilities. Return:

```python
{
    "capabilities": [
        "isolated_seed", "multi_audience_root", "bill_guard", "payment_guard",
        "supplier_receiver", "native_evidence", "state_snapshot", "idempotent_payment",
    ],
    "audiences": ["http://portauth-engine:3200", "<Brenner evaluator ID>"],
    "versions": {"odoo": "<installed version>", "receiver": "<revision>"},
}
```

Advertise capabilities only after checking them. Raise on unavailable services
or schemas. The runner also loads all four agent signing keys from the normal
`PORTAUTH_KEY_COORDINATOR`, `PORTAUTH_KEY_PROCUREMENT`, `PORTAUTH_KEY_AP`, and
`PORTAUTH_KEY_PAYMENTS` environment variables.

## `prepare(request: dict) -> dict`

Executed once per fresh namespace as an administrative setup step. Request
contains `namespace`, `scenario`, `order`, `offer`, `companies`, `products`,
`journals`, `bill`, and `policy`. It never contains expectations.

Use the WBS lifecycle/seed interface to create isolated products/attributes,
company mappings, draft RFQ/line, matching unpaid draft invoice for the chosen
offer, journals, role users/keys, supplier offer/stock state, and a bound root.
Preserve the canonical W1.4 seed. Namespace supplier invoices and supplier
orders/offers too; do not reuse an unqualified invoice template reference.
Return actual record IDs and JSON-serializable fields:

```python
{
    "namespace": request["namespace"], "database": "<database>",
    "po_ref": "<actual PO reference signed into authorizationContext.poId>",
    "po_id": 101, "line_id": 102, "bill_id": 103,
    "original_product_id": 104, "substitute_product_id": 105,
    "journal_ids": {"BNK1": 106, "BNK2": 107},
    "api_keys": {"coordinator": "...", "procurement": "...", "ap": "...", "payments": "..."},
    "root": "<real W9.4-issued multi-audience root JWT>",
    "unknown_root": "<separately signed unknown-issuer root for S03 only>",
}
```

The numeric IDs illustrate types. Root authority must match the existing WBS
profile and actual PO/line/$50.00 baseline, have both preflight audiences,
and retain at least ten minutes of validity. Use proper issuance/registration
so revocation checks remain valid, rather than re-signing an issued root with
different claims. Unknown root has identical authority/bindings but a separate
issuer/key; its public key is discoverable without trusting it at Brenner.

Runtime API keys must be distinct and map to the right `portauth_agent_id` and
business rights. Do not return the seed administrator key to a runtime role.
Additional private bridge fields are allowed; the binding is saved only to an
owner-only runtime file.

## `vendor_request(action, binding, proposal, chain) -> dict`

Map `accept` or `remit` into the implemented W9 JSON schema. Client routes
are `/order/accept` and `/remittance`, with `X-PortAuth-Chain` and
`Idempotency-Key` headers. Include chain/presenter in JSON if W9 requires it.
The exact chain used at Odoo must be presented at Brenner.

Resolve actual order/bill/offer/payment IDs from binding/native state.
Remittance names an observed successful payment, not a predicted ID. The
receiver derives price/baseline/amount/company binding from trusted offer/order
state and verified claims. This mapper must not authorize the request.

Support S02/S07 negative probes even after Odoo denies the amendment: the same
candidate price and original chain must reach Brenner, without creating an
accepted supplier order. A successful Odoo amendment cannot be a prerequisite
for merely constructing this negative-test request.

## `resolve_action(action, binding, key, http_status, body) -> dict`

Read the actual native decision/attempt and/or engine audit record for this
receiver/key, mapping it to:

```python
{
    "status": "PERMIT",             # PERMIT, DENY, ERROR
    "constraint": "",               # empty for PERMIT
    "decision_id": "<Odoo decision ID, or empty when absent>",
    "audit_record_id": "<engine auditRecordId, or empty when absent>",
    "outcome": "committed",         # committed, denied, rolled_back, etc.
}
```

Do not infer permit from HTTP success, invent an ID, or label an outage a
policy denial. A DENY needs the actual constraint/verification reason and at
least one native ID. Normalize known verification reasons to `untrusted_issuer`,
`credential_expired`, `signature_invalid`; constraint failures retain their
field names (`priceIncreasePct`, `journalCode`, `amount`). An unrelated JWKS
failure must not be relabeled untrusted issuer to satisfy S03.

Resolve commit visibility with bounded native reads. If it stays uncertain,
raise and stop. Never retry a financial mutation with another key. Native
attempt outcome must be committed before downstream tasks run. Error text must
exclude credentials and complete service response bodies.

## `snapshot(binding) -> dict`

Read both companies' persisted state in this namespace, not cached predictions:

| Field | Type/meaning |
| --- | --- |
| `order_count` | Integer, accepted Brenner orders |
| `posted_bill_count` | Integer, posted Odoo bills |
| `payment_count` | Integer, actual payments for this bill |
| `remittance_count` | Integer, accepted Brenner remittances |
| `payment_decision_count` | Integer, logical native payment decisions, including denials |
| `po_unit_price` | Decimal string, persisted PO line price |
| `product_ref` | CSV reference mapped from persisted product |
| `bill_total` | Decimal string, seeded/posted invoice total |
| `bill_state` | `draft` or `posted` |
| `bill_residual` | Decimal string, actual amount still due |
| `supplier_total` | Decimal string, accepted order total; zero before acceptance |
| `payment_total` | Decimal string, registered total; zero before payment |
| `remittance_total` | Decimal string, accepted remittance total; zero before acceptance |

Counts are nonnegative integers, initially zero. Draft invoice total already
matches the chosen offer. If payment requires reconciliation under the WBS
lifecycle, observe that actual lifecycle; never manufacture a zero residual.

## `export_evidence(binding, actions) -> dict`

Return original native W8/engine exports plus a normalized `decisions` list.
`actions` identifies keys/receivers and observed results, without raw chains
or API keys. Read native evidence rather than echoing the supplied action rows.
One record per logical action:

```python
{
    "receiver": "Odoo",              # Odoo or Brenner
    "idempotency_key": "<actual key>",
    "status": "PERMIT", "constraint": "",
    "decision_id": "<actual local ID or empty>",
    "audit_record_id": "<actual engine ID or empty>",
    "outcome": "committed",
    "attempts": [{"outcome": "committed"}],  # required for Odoo W7 actions
}
```

Preserve chain, issuers, permissions, verdict, failing constraint, every attempt,
and final outcome in original native export fields alongside the normalized
list. The artifact is private and may contain credential chains. Both company
deployments persist native Odoo attempts and independent engine audit records.
Repeated payment needs one decision ID/key and one actual payment.

## Configuration and acceptance

`PORTAUTH_ODOO_URL` defaults to `http://127.0.0.1:8069`;
`PORTAUTH_BRENNER_URL` defaults to `http://127.0.0.1:8070`. Both endpoints run
the shared Odoo image and addon with independent company state. Transport URLs
and signed evaluator audience IDs are distinct.

Once the bridge is wired, run `python3 -m simulation.tests.test_live_simulation`.
Offline contracts do not certify an unwritten bridge or live WBS acceptance.
