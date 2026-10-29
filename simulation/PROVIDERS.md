# Live bridge provider helpers

`simulation.wbs_bridge` implements the six public functions in
[INTEGRATION.md](INTEGRATION.md) and composes the helpers below. The governing
ownership contract is [version 1.1](../docs/kyndryl-integration-contracts-v1.md).
The bridge performs no authorization, business writes, state prediction, root
signing, or payment reconciliation itself.

Production implementations are `simulation.finance_provider`,
`simulation.evidence_provider`, and `simulation.vendor_provider`. The combined
setup writes their configuration to `.portauth/integration.env`. Offline tests
use explicit doubles; production never imports them. Current lifecycle details
are in [the shared-chain implementation](../docs/shared-chain-lifecycle.md).

## Configuration

Use the existing runner, with importable provider module names supplied by the
three owners:

```bash
export PORTAUTH_SIMULATION_BRIDGE=simulation.wbs_bridge
export PORTAUTH_SIMULATION_FINANCE_PROVIDER=simulation.finance_provider
export PORTAUTH_SIMULATION_EVIDENCE_PROVIDER=simulation.evidence_provider
export PORTAUTH_SIMULATION_VENDOR_PROVIDER=simulation.vendor_provider
python3 -m simulation.run --suite full
```

These are the bundled production adapters. Set these environment variables in the
runner's process, or source the generated integration environment. The modules authenticate their setup/read calls using their
owner's configuration. Setup administrator credentials never become runtime
role keys. Existing `PORTAUTH_ODOO_URL`, `PORTAUTH_BRENNER_URL`, signing keys,
encoded chain headers, namespaces, and idempotency conventions remain intact.
The client refuses HTTP redirects so role keys/credential chains cannot be
forwarded to another URL. A repeated payment must retain the same wizard,
bill, journal, amount and chain; changed native decision/audit correlation or
an extra logical payment decision stops the script before remittance.

The setup command selects the production providers. There is no buyer-only mode, automatic reseed, HTTP task server,
or financial retry. Missing configuration, helpers, schemas or readiness fails
preflight. Exceptions crossing the provider boundary are replaced with a bounded
message that omits provider exception text and service response bodies.

## Provider preflight

Each module exports `preflight() -> dict`, returning:

```python
{
    "capabilities": ["<only capabilities verified against real installed services>"],
    "audience": "<this receiver's actual evaluator ID>",
    "versions": {"<service-name>": "<installed-version-or-revision>"},
}
```

Required capability checks by owner:

| Provider | Required capabilities |
| --- | --- |
| Finance | `isolated_seed`, `bill_guard`, `payment_guard`, `state_snapshot`, `idempotent_payment` |
| Evidence | `native_evidence`, `idempotent_payment` |
| Vendor | `isolated_seed`, `multi_audience_root`, `supplier_receiver`, `native_evidence`, `state_snapshot` |

Finance checks guards, supported lifecycle, seed access and all role identities,
business rights and distinct API keys. Evidence checks durable models, attempts,
authenticated lookups, commit receipts and exports. Vendor checks receiver and
independent verifier reachability, root trust, revocation, issuance, supplier
isolation and reads. Preflight must be read-only. Finance and Evidence name the
same Odoo evaluator; Vendor names a different evaluator. Versions must be
nonempty and consistent across providers. The bridge advertises the aggregate
eight capabilities only after all checks succeed, including support for the
Finance-owned `bill_id` profile keyword. A helper's mere existence is not a
capability check.

## Finance adapter (Person 2)

```python
def prepare(request: dict) -> dict: ...
def snapshot(binding: dict) -> dict: ...
```

`prepare` receives the exact nine request fields from `INTEGRATION.md`, without
expectations. It returns `namespace`, `database`, `po_ref`, `po_id`, `line_id`,
`bill_id`, `original_product_id`, `substitute_product_id`, `journal_ids`, and
`api_keys`, plus additive private buyer mapping fields if needed. It does not
return roots. Records and role keys must be real, namespace-isolated and
created only once; the provider rejects existing namespaces durably. Keep the
canonical seed intact. The original PO remains a draft RFQ at its signed
baseline; its linked draft/unpaid bill already matches the selected offer.

`snapshot` returns actual `posted_bill_count`, `payment_count`, `po_unit_price`,
`product_ref`, `bill_total`, `bill_state`, `bill_residual`, and `payment_total`.
Use the types and semantics in `INTEGRATION.md`; do not return predicted payment
references or residuals. The financial guards, not the script's local match,
derive/check exact PO/bill/vendor/company/currency relationships.

Finance also supplies `portauth_chain.profiles.d2_claims(d1, now, *, bill_id=None)`
as specified in contract section 6. Person 1 calls it with the actual bill ID
as a string, then uses the normal Wallet/Delegator. No production fallback
constructs this missing profile. d3 retains its exact bill constraint.

The bundled Finance implementation is `simulation.finance_provider`; set
`PORTAUTH_SIMULATION_FINANCE_PROVIDER=simulation.finance_provider`. It calls
the administrator-only `finance_preflight`, `prepare_scenario` and
`scenario_state` methods of Odoo's `portauth.finance.scenario` model over
JSON-2, with `PORTAUTH_ODOO_URL` (default `http://localhost:8069`),
`PORTAUTH_ODOO_DATABASE` (default `portauth_test`) and
`PORTAUTH_FINANCE_ADMIN_KEY` (required: the `setup_key` printed by
`scripts/seed_canonical.py`; never a runtime role key). Its preflight first
checks the exact-bill profile, then reports only the capabilities the server
verified; `idempotent_payment` stays withheld until the guard's
`execute_authorized` helper and the `portauth.decision` and `portauth.attempt`
models are installed. Failures raise a bounded `IntegrationError` naming the
method and HTTP status, never a response body.

## Evidence adapter (Person 3)

Use `PORTAUTH_SIMULATION_EVIDENCE_PROVIDER=simulation.evidence_provider`. It
uses the same Odoo URL/database and `PORTAUTH_FINANCE_ADMIN_KEY` as Finance,
with authenticated namespace-scoped native reads; no role keys or HTTP success
bodies substitute for evidence.

```python
def resolve_action(action, binding, key, http_status, body) -> dict: ...
def snapshot(binding: dict) -> dict: ...
def export_evidence(binding: dict, actions: list[dict]) -> dict: ...
```

`resolve_action` performs an authenticated, namespace/role-scoped read for
`amend`, `post`, or `pay` (including repeated payment). It receives the ordinary
HTTP status/body for correlation; neither proves authorization or commit.
Return `{}` or `{"outcome": "pending"}` / `in_progress` / `unknown` while commit
visibility is unresolved. The bridge makes at most five native reads, spaced
0.2 seconds apart, and never repeats a financial write. Each provider read must
also have a bounded transport timeout. Fail on outages rather than misreporting
them as pending or policy denials.

A resolved native record includes:

```python
{
    "receiver": "Odoo", "idempotency_key": "<actual key>",
    "status": "PERMIT", "constraint": "",
    "decision_id": "<local W7 decision ID>",
    "audit_record_id": "<engine auditRecordId, or empty if absent>",
    "outcome": "committed",
    "attempts": [{"outcome": "committed"}],
}
```

Return `DENY` only with a native ID, the actual failed constraint/reason and
final `denied` outcome. A permit followed by rollback remains `rolled_back`;
the task stops. Nonfinal outcomes never become commits. `ERROR` stops the task.
Odoo requires a local W7 ID and all actual attempts. The final attempt matches
the logical outcome, or is `replayed` for a `PERMIT` logical record whose outcome
remains `committed`. Keep local `decision_id` distinct from
the engine ID: `AuthorizationResult.decision_id` maps to `audit_record_id` here.
Normalize only known verification reasons; preserve original private evidence.
An unrelated JWKS outage is never `untrusted_issuer`.

`snapshot` returns `{"payment_decision_count": <nonnegative integer>}`, counting
logical payment decisions, including denials but excluding wizard creation.

`export_evidence` receives deduplicated query descriptors containing only
`receiver`, `idempotency_key`, and `action`. It independently reads native
evidence and returns `{"decisions": [<resolved native records>], ...}` with
original chains, issuers, permissions, evaluations, constraints, all attempts
and final outcomes in additional private fields. Do not echo caller verdicts.
Return exactly one record for each requested key, none for an empty list.
An identical payment replay returns the same logical ID and original audit
correlation. The bridge preserves the complete original export under
`native.Odoo` alongside its normalized `decisions` array.

## Vendor adapter (Person 4)

```python
def prepare(request, buyer_binding, audiences) -> dict: ...
def vendor_request(action, binding, proposal, chain) -> dict: ...
def resolve_action(action, binding, key, http_status, body) -> dict: ...
def snapshot(binding) -> dict: ...
def export_evidence(binding, actions) -> dict: ...
```

The bridge calls Finance setup first and validates buyer IDs/keys before Vendor
setup. `buyer_binding` contains only namespace, database, PO reference/ID, line,
bill, products and journal IDs; it excludes buyer API keys. `audiences` contains
both verified evaluator IDs. Vendor setup creates isolated supplier records and
issues/stores a revocation-compatible root bound to those actual buyer records.
Return `namespace`, `root`, `unknown_root` for S03, and additive private supplier
fields. Do not overwrite buyer fields. Never re-sign an unregistered root or
reset a used namespace. Partial setup failures leave records for inspection;
the bridge performs no destructive cleanup/reseed.

`vendor_request` owns the exact `/order/accept` or `/remittance` body schema.
It must support negative order probes before any successful buyer amendment,
preserving the candidate price and chain. For remittance, independently read
the observed successful payment and supplier order references. Never predict a
payment ID. The bridge copies inputs to prevent accidental mutation of the
task's bindings/chain; the receiver remains responsible for authorization.

Vendor `resolve_action` and `export_evidence` follow Evidence's contracts with
`receiver="Brenner"` for `accept` and `remit`. Native audit/receipt IDs must be
real; Odoo attempt rows are not required. Originals are preserved under
`native.Brenner`. `snapshot` returns actual `order_count`, `remittance_count`,
`supplier_total`, and `remittance_total` for the namespace.

Runtime vendor requests retain `X-PortAuth-Chain` and `Idempotency-Key`; the
mapper cannot add transport headers. Coordinate any receiver transport-auth
extension with Person 1 before relying on it. A body presenter is never proof
of identity, and audience/revocation checks must remain enabled.

## Delegation registration extension

Vendor additionally exports `register_chain(chain: list[str]) -> dict`. The live
bridge calls it immediately after each local mint and before presenting the
chain. It must confirm real issuer registration, or raise and stop downstream
work. The wallet's offline mint operation itself remains local. See
[shared-chain lifecycle](../docs/shared-chain-lifecycle.md) for authentication,
exact-token binding, ancestor revocation, and failure semantics.
