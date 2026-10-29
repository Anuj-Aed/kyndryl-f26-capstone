# Kyndryl capstone integration contracts

**Version:** 1.2 — implemented script integration and registered shared chain\
**Date:** October 29, 2026\
**Audience:** The five PR authors and their coding agents\
**Reference implementation:** PR #9 at `54d4b48cece9407da4b04bfc75ebd78f65526e16`

## 1 Scope and precedence

Implement the four buyer roles as deterministic Python scripts in the existing simulation. Reuse PR #9's role modules, HTTP client, fixtures, runner, reports, and timeline. No LLM, four-agent HTTP service stack, task queue, or second runner is required for this increment. The simulation still calls real Odoo and Brenner HTTP endpoints; authorization, business writes, idempotency, and evidence belong to those services.

This revision supersedes version 1.0. In particular, it removes the required `POST /task` protocol, UUID-derived simulation keys, mandatory payment convenience endpoint, and automatic bill rewriting during posting. It also distinguishes local decision IDs from engine audit IDs using PR #9's existing result schema.

The WBS 3 acceptance text is revised for script handoff. HTTP standing-agent acceptance is deferred, not implemented by these scripts. If a separate sponsor/course criterion still requires `POST /task`, track it explicitly; do not report script calls as HTTP delivery or as process-level agent isolation.

The PR #9 foundation has been extended with the production bridge and underlying WBS services. Marked **new** interfaces below describe the original team assignments. The implemented shared issuance, registration, revocation, and observed-payment contracts are specified in [shared-chain lifecycle](shared-chain-lifecycle.md). See [completion review](cross-company-completion-review.md) for verified outcomes and remaining merge gates.

Use this document for ownership and cross-PR decisions. Use `simulation/INTEGRATION.md` for the exact six bridge functions and existing runtime schemas. Preserve PR #9's wire shapes; if either document must change, update both and the affected contract tests together. Do not silently implement conflicting interpretations.

## 2 Ownership and dependency boundaries

| Person | Assigned cards | Remaining responsibility | Shared code ownership |
|---|---|---|---|
| 1 / A | W3.2–W3.6 | Complete live role/client integration, outgoing handoffs, and the production bridge | `simulation/buyer/`, `simulation/task.py`, `simulation/clients.py`, **new** `simulation/wbs_bridge.py` |
| 2 / B | W1.4, W6.2–W6.4 | Real isolated seed/lifecycle, bill and payment guards, policy map, buyer state reads | Finance model extensions, seed helpers, buyer read interfaces, finance profile additions |
| 3 / C | W7.1–W7.5 | Durable decisions/attempts, rollback/retry/concurrency, native lookup and evidence extraction | Shared Odoo guard/evidence hooks, evidence models, native read helpers |
| 4 / D | W9.1–W9.5 | Brenner receiver, trusted roots, isolation, valid two-audience issuance, supplier state/audit reads | `brenner/`, vendor helpers, audience/issuance extension, vendor Compose overlay |
| 5 / E | W1.2, W1.5, W3.7, W10.1, W10.2 | Finish CI and run PR #9 against the real integrated stack | Workflows, combined Compose/setup, integration tests, existing runner/report presentation wiring |

A owns the bridge module and composes provider helpers from B/C/D. Those owners supply and test their own live helpers; A must not reconstruct their business logic in the bridge. E owns final cross-component acceptance. B and D jointly review changes to `portauth_chain/profiles.py`. C owns changes to shared `guard.py` and any audit/error response metadata. Coordinate addon manifest/import edits. Do not modify pinned `vendor/portauth` source to bypass a mismatch.

PR #9 supplies a baseline, not five packages to rewrite. W3.7 is partly implemented by its existing runner; E's remaining work is real integration and acceptance, not another orchestration framework.

## 3 Existing runtime contracts to preserve

### Identifiers and idempotency

Use the existing run directory ID and per-scenario namespace. Scenario IDs such as `S01` are not globally unique by themselves. Do not hardcode actual Odoo integer IDs into CSVs or role logic.

Keep the key construction in `Task.perform`:

```python
logical_action = "pay" if checkpoint == "pay_repeat" else checkpoint
key = "sim:" + sha256(
    f"{binding['namespace']}:{receiver}:{logical_action}".encode()
).hexdigest()[:40]
```

Receiver labels are exactly `Odoo` and `Brenner`. Checkpoints are `amend`, `accept`, `post`, `pay`, `pay_repeat`, and `remit`. The repeated-payment case reuses `pay`'s key, chain, and wizard. Transient wizard creation uses `key + ":wizard"`; it is not a second logical payment decision.

Do not replace this convention with version 1.0's UUID keys. Do not generate a new key to recover from timeout. A fresh run uses a fresh namespace; an existing namespace is not reseeded to reset its authorization baseline.

### Value and credential conventions

- CSV money values are decimal strings; fixture quantities are positive integer strings. Use exact decimal arithmetic for fixture/proposal checks. RPC numeric conversion does not make caller-supplied totals authoritative.
- Odoo record IDs are positive integers. Signed PO-line and bill bindings use strings matching actual IDs. UTC timestamps and existing JWT epoch timestamps retain their current semantics.
- Keep `portauth_chain.header.encode_chain`: unpadded base64url of the compact JWT array. Odoo's encoded header limit is 32 KiB; idempotency keys remain printable ASCII, 1–128 characters.
- Keep the server-configured verifier location, trusted Odoo user-to-agent identity, and two-second verifier transport timeout. No request context flag can select a presenter, verifier, or authorization bypass.
- Use `Wallet`/`Delegator`; load a fresh wallet with the sending role's key for each delegation. The receiving role must not reuse its predecessor's wallet signer.
- The current PO guard supports a draft RFQ. Do not add an unguarded confirmation operation to advance the demo.

### Decision ID naming

| Boundary | Local logical evidence ID | Engine audit ID |
|---|---|---|
| Existing `AuthorizationResult` | Not represented | `decision_id` |
| Simulation `ActionResult` and native export normalization | `decision_id` | `audit_record_id` |
| Proposed internal evidence UUID | May be named `action_id` internally | Stored per attempt |

Map these explicitly. `AuthorizationResult.decision_id` becomes simulation `audit_record_id`, not simulation `decision_id`. A native local decision identifier becomes simulation `decision_id`. Missing simulation IDs are empty strings, as required by the current dataclass. Never invent an ID or relabel a local UUID as a signed engine audit record.

## 4 Script roles and handoff

The existing `simulation.run.execute(task)` sequences the roles. Keep one orchestrator. Function calls and the evolving chain provide the handoff for this increment; a local task file may be added only if needed, not as a prerequisite. No `POST /task`, task polling API, persistent task worker, or four agent containers are required.

| Role module | Input authority | Behavior and outgoing handoff |
|---|---|---|
| `buyer/coordinator.py` | Root, coordinator signer | Consume the structured fixture message, mint d1, pass the procurement context; no Odoo business write |
| `buyer/procurement.py` | d1, procurement identity/signer | Deterministic product mapping; guarded amendment; same-chain vendor order; after success mint bill-bound d2 and pass to AP |
| `buyer/accounts_payable.py` | d2, AP identity/signer | Locate/match the linked bill; request guarded posting; after committed success mint d3 and pass to Payments |
| `buyer/payments.py` | d3, Payments Odoo identity | Register payment; verify committed native state; send actual remittance; report outcome |

A moves/encapsulates outgoing d2 creation in the Procurement role and d3 creation in the AP role. At the reference PR #9 revision these happen at the beginning of the receiving functions; do not accidentally delegate twice when moving them. Coordinator already mints d1. Negative credential transformations remain clearly identified test/probe behavior, separate from normal role handoff.

The shared process may load all role keys for the simulation. That is not process-level security isolation. Runtime Odoo calls must still use the correct role API key, and each wallet operation must use the intended sending signer. Role code must not use the administrative setup credential to execute business actions. Coordinator may have a configured identity/key but performs no Odoo business writes.

Retain PR #9's separation of actor inputs from `expectations.csv`. Supplier offers and parsed messages are proposals. Buyer guards and Brenner independently authorize the requested actions. The bridge never predicts a verdict from the scenario name or expected result.

Advance only after a real permit with a committed business outcome and matching native state. Denial, outage, rollback, missing evidence, or uncertain completion stops downstream actions. Payment followed by failed remittance is paid/remittance-pending; do not pay again to retry the notification. The 7.8% and tampered-chain scenarios may independently probe Brenner after Odoo denies; that is an explicit negative-test branch, not continuation of an approved purchase.

## 5 Production bridge and provider contracts

**New module owned by A:** `simulation/wbs_bridge.py`.

Configure the existing runner with:

```bash
export PORTAUTH_SIMULATION_BRIDGE=simulation.wbs_bridge
```

Implement these exact six functions, with return shapes defined in `simulation/INTEGRATION.md`:

```python
def preflight() -> dict: ...
def prepare(request: dict) -> dict: ...
def vendor_request(action, binding, proposal, chain) -> dict: ...
def resolve_action(action, binding, key, http_status, body) -> dict: ...
def snapshot(binding) -> dict: ...
def export_evidence(binding, actions) -> dict: ...
```

| Bridge function | Live provider responsibilities | Composition owned by A |
|---|---|---|
| `preflight` | B checks seed/guards/rights; C checks models/lookup/receipt support; D checks receiver, audience, trust and issuance | Aggregate verified capabilities and actual evaluator IDs; raise on missing support |
| `prepare` | B creates isolated buyer records and role mappings; D creates isolated supplier records and issues bound roots | Coordinate admin-only setup; combine actual IDs/private bindings without copying expectations |
| `vendor_request` | D supplies a mapper for its exact receiver payload schema | Delegate to D; no authorization or predicted outcomes |
| `resolve_action` | C resolves Odoo native evidence; D resolves Brenner native evidence/audit | Route by action, normalize names and commit outcome |
| `snapshot` | B reads actual Odoo state; D reads actual supplier state | Combine the complete namespace-scoped snapshot |
| `export_evidence` | C supplies original buyer evidence; D supplies original vendor/audit evidence | Preserve originals and construct one normalized decision entry per logical action |

Each provider supplies documented importable helpers to A with the request/return fields below. Provider module locations may follow their owner packages; only A's `simulation.wbs_bridge` entry point is fixed. Do not make B/C/D all edit the bridge module.

### Preflight

Required capabilities are exactly:

```python
{
    "isolated_seed", "multi_audience_root", "bill_guard", "payment_guard",
    "supplier_receiver", "native_evidence", "state_snapshot", "idempotent_payment",
}
```

Return `capabilities`, two distinct actual `audiences`, and service `versions`. Check real readiness/schema/trust; do not advertise flags merely because a helper exists. Missing support fails before company records are created. PR #9's full runner requires both receivers; do not add an undocumented buyer-only fallback. Existing separate buyer-only development tools can remain.

### Prepare and private binding

B/D providers receive the existing request fields: `namespace`, `scenario`, `order`, `offer`, `companies`, `products`, `journals`, `bill`, `policy`. They never receive expectations. They must not use a scenario ID to manufacture its expected business outcome.

Return the following current binding shape; example IDs are illustrative:

```json
{
  "namespace": "run-id-S01",
  "database": "portauth_test",
  "po_ref": "PO-RUN-S01",
  "po_id": 101,
  "line_id": 102,
  "bill_id": 103,
  "original_product_id": 104,
  "substitute_product_id": 105,
  "journal_ids": {"BNK1": 106, "BNK2": 107},
  "api_keys": {
    "coordinator": "<private-role-key>",
    "procurement": "<private-role-key>",
    "ap": "<private-role-key>",
    "payments": "<private-role-key>"
  },
  "root": "<real-multi-audience-root>",
  "unknown_root": "<separate-unknown-issuer-root-for-S03>"
}
```

B supplies the actual buyer fields and four distinct API keys mapped to the correct `portauth_agent_id`/rights. D supplies roots and supplier namespace/offer IDs as additional private fields. `unknown_root` is required for S03. The root binds the actual PO reference/line, original $50 unit price, USD, existing root authority, both audiences, and at least ten minutes of remaining validity. A checks consistency; receivers still verify cryptography/revocation.

Preserve the canonical W1.4 seed. Create independent buyer and supplier records for every scenario namespace, including supplier invoice/order/offer references and inventory allocation. Never reset/reissue an existing run to obtain a fresh baseline. Store bindings only in owner-readable runtime files; do not add keys or JWTs to public events or committed fixtures.

### Scenario and bill lifecycle

Use PR #9's existing fixtures: 100 keyboards at $50, a $52.45 offer yielding $5,245, a $53.90 offer yielding the 7.8% case, and a 160-keyboard template yielding the $8,392 payment-cap case. Tax, freight and discounts are zero. Preserve the other scenarios and their actual CSV definitions.

Administrative setup creates the draft bill already matching the chosen offer and quantity. This is a controlled supplier invoice fixture, not an authorization bypass: it starts unposted/unpaid and is linked to the scenario PO line/vendor. The initial PO remains the original product/$50 baseline. Runtime AP posts the bill through its guard; it does not create, rewrite, or silently synchronize bill lines. Reject mismatches.

B proves on the pinned Odoo image that the supported RFQ/bill lifecycle works without an unguarded confirmation or manual accounting step. If payment/reconciliation requires additional legitimate server setup, B owns and documents it. Snapshot must read the real residual; it must not report zero by prediction.

## 6 Live HTTP calls and financial authorization

Keep `LiveBackend`'s direct JSON-2 flow:

| Action | Existing call |
|---|---|
| `amend` | `purchase.order.line/write` with actual line/product IDs and proposed price |
| `post` | `account.move/action_post` with the exact bill ID |
| Payment preparation | `account.payment.register/create` with the role key, journal/amount, active bill context, and `key + ":wizard"` |
| `pay` / `pay_repeat` | `account.payment.register/action_create_payments` with the same wizard and payment key |
| `accept` / `remit` | Brenner `/order/accept` and `/remittance` using D's payload mapper |

The new `account.move/portauth_register_payment` convenience method proposed in version 1.0 is NOT required. Do not implement a parallel payment path just to satisfy that old document.

JSON-2 sends the role's API key, configured database, existing encoded chain and stable idempotency key. B guards the actual bill posting and wizard payment methods, including direct/alternate RPC access. Wizard creation is not authorization to pay. B derives/checks actual bill, vendor, PO relation, company, currency, balance, journal and amount at the protected method. A's proposed amount or active context never replaces those checks.

### Signed bill scope

B adds a backward-compatible profile argument:

```python
def d2_claims(d1, now, *, bill_id: str | None = None) -> dict: ...
```

The live script handoff supplies `str(binding["bill_id"])` and adds this narrowing constraint to d2, retained by d3:

```json
{"type":"StringPatternConstraint","field":"billId","matchType":"exact","pattern":"103"}
```

A adapts the outgoing builder passed to `Task.delegate` so it supplies that keyword without losing expiry/profile behavior. Existing fixtures may still build legacy profiles, but B's new financial guards require an exact bill binding. C recognizes `billId` in safe denial diagnostics. D supplies it in remittance verifier context.

Preserve the four existing baseline bindings unchanged across the chain: `authorizationContext.poId`, `.lineId`, `.originalPrice`, `.currency`. d2's posting window is its signed validity interval. d3 retains the at-most-30-minute expiry, parent-expiry cap, $8,000 limit, and BNK1 restriction. Do not introduce an unsigned deadline or widen permissions.

Every inherited constraint needs its field at every applicable receiver. B's financial context includes actual `vendorRef`, actual/projected `amount`, `priceIncreasePct` derived from the linked PO and signed original price, the four-field `authorizationContext`, exact `billId`, and the actual payment `journalCode` where required. Treat parsed JWT payloads as untrusted candidates until the complete chain is verified. Do not put `action` or `resource` inside `authorize()`'s `context` argument.

Canonical resources are `/purchase-orders/{encoded-po-name}/lines/{line-id}`, `/vendor-bills/{bill-id}`, and `/vendor-bills/{bill-id}/payments`. Build IDs from loaded records. Retain normal Odoo business responses and human behavior; do not add a direct `commit()` or business-record `sudo()` in these adapters.

## 7 Evidence and native result resolution

C supplies real logical decisions, attempts, and commit visibility; D supplies corresponding vendor audit/receipt reads. A adapts them through the existing bridge signature:

```python
resolve_action(action, binding, key, http_status, body) -> dict
```

Return exactly the current simulation result fields:

```json
{
  "status": "PERMIT",
  "constraint": "",
  "decision_id": "<local-native-decision-id-or-empty>",
  "audit_record_id": "<real-engine-auditRecordId-or-empty>",
  "outcome": "committed"
}
```

Statuses are `PERMIT`, `DENY`, and `ERROR`. Denials identify the actual failed constraint/verification reason. Preserve the known normalized reasons `untrusted_issuer`, `credential_expired`, `signature_invalid`, and field names such as `priceIncreasePct`, `journalCode`, and `amount`. Preserve the original native reason alongside normalization in private exports. Never relabel an unavailable JWKS as an unknown issuer to pass S03.

A successful HTTP response alone is not a permit or proof of commit. Resolve the receiver/key against actual native state and audit data with bounded reads. A real permit followed by rollback must not become a committed result. Outage, missing evidence, in-progress work or uncertain state must raise `IntegrationError` or return `ERROR`, stopping the scenario. Do not classify those conditions as expected policy denials. Expected allow/deny results require at least one actual native ID; Odoo's W7 evidence must be present for live acceptance.

PR #9's HTTP helper passes only status/body into this bridge. Do not make live resolution depend on new response headers that this client does not expose. C may add backward-compatible audit headers, but the authoritative bridge lookup is by authenticated receiver/key/native records. Keep error text bounded and secret-free.

### Guard and adapter hook

C provides this **new shared Odoo helper**; B and C migrate guarded methods to it together:

```python
def execute_authorized(env, *, operation, resource, fingerprint_data, action):
    """Gate/replay an execution, collect its authorization and return its business result."""
```

The helper obtains the logical action gate and checks replay/conflict before invoking the server-created zero-argument `action` callback. The callback prepares/locks the actual candidate, calls the existing `require_authorized` once before business mutation, performs the ordinary action, verifies its persisted effects, and returns its JSON-compatible result. The existing helper still calls the verifier and reports the result to the private execution scope before returning/raising. No RPC context flag grants a bypass. Preserve the PO adapter's locks/savepoint/consistency checks.

For a direct payment wizard call, derive the stable target identity without rejecting an already-paid bill before the replay check. The fingerprint covers the bill, journal, requested amount/currency and other actual semantic inputs; exclude transient wizard ID, observed residual and mutable execution state. B/C must ensure a changed requested amount is a conflict while an identical completed payment can replay its receipt. The simulation reuses its wizard in S08. Do not claim restart/resume support without explicit state recovery tests; a failed/uncertain run already stops.

### Durable identity and transaction rules

- The unique logical key is `(receiver_id, trusted_presenter_id, idempotency_key)`. Store a hash of operation, canonical resource, normalized requested inputs and the complete ordered credential chain digest.
- Hash canonical JSON using sorted keys, compact separators, UTF-8, `ensure_ascii=False`, `allow_nan=False`, preserving array order. Normalize known decimal inputs/defaults. Changed payload or credentials under the same key conflict; they never overwrite old authorization.
- `portauth.decision` represents one logical action. Distinct retries create `portauth.attempt` rows and may have distinct engine audit IDs. Wizard preparation must not inflate the logical payment-decision count.
- Independently persist evidence so business rollback does not erase it. Transaction callbacks and recovery maintain committed/denied/rolled-back outcomes. Never infer rollback merely from timeout or worker disappearance.
- Serialize same-key mutation across workers. Rebuild trusted state and reauthorize new execution attempts after rollback. A completed duplicate replays the stored business result/original audit correlation without repeating the mutation or minting an audit ID.
- Commit the duplicate-suppression receipt atomically with business mutations. Separate post-commit logging alone leaves a crash window that could duplicate payment. Fail closed before mutation if required evidence/idempotency coordination is unavailable.
- Expose authenticated, role-scoped read helpers for bridge lookup and export. They must not authorize actions or disclose other roles' secrets. A proposed JSON-2 `portauth.decision/lookup_action` is acceptable; C documents its actual read-only schema to A.

The minimum shared evidence contains receiver/presenter/key, operation/resource/request hash, local decision ID, each attempt, engine audit ID/verdict/reason, and transaction outcome. `portauth.trusted_issuer` records configuration metadata; it is not a replacement verifier. Raw chain/evaluation evidence needed for export is restricted, never part of public timeline events.

## 8 Snapshot and evidence export

### Snapshot

The bridge returns the complete current shape expected by `checked_snapshot`. Read both companies' persisted, namespace-scoped state:

| Fields | Producer | Type |
|---|---|---|
| `posted_bill_count`, `payment_count`, `payment_decision_count` | B/C | Nonnegative integers |
| `order_count`, `remittance_count` | D | Nonnegative integers |
| `po_unit_price`, `bill_total`, `bill_residual`, `payment_total` | B | Finite nonnegative decimal strings |
| `supplier_total`, `remittance_total` | D | Finite nonnegative decimal strings; zero before acceptance |
| `product_ref` | B | Actual product mapped back to its CSV reference |
| `bill_state` | B | `draft` or `posted` |

Counts initially equal zero, including payment decisions. The draft bill already has the offer total. S01 ends with one accepted order, one posted $5,245 bill, one actual $5,245 payment, zero actual residual and one remittance. S05 posts the $8,392 bill but denies payment above $8,000. A payment denial leaves a real unpaid bill. Do not turn predicted values into a snapshot.

### Export

`export_evidence(binding, actions)` preserves original native buyer/vendor/engine exports and returns a normalized `decisions` array. Do not generate that array by echoing the supplied `actions`; independently read native evidence. Each `(receiver, idempotency_key)` appears once:

```json
{
  "receiver": "Odoo",
  "idempotency_key": "sim:<actual-key>",
  "status": "PERMIT",
  "constraint": "",
  "decision_id": "<same-local-native-id-as-resolve_action>",
  "audit_record_id": "<same-real-engine-id-as-resolve_action>",
  "outcome": "committed",
  "attempts": [{"outcome":"committed"}]
}
```

Odoo entries require actual attempt records and a final attempt outcome matching the resolved action. A committed logical permit may instead end with an actual `replayed` attempt; retain `outcome=committed` on the logical record and preserve the replay attempt verbatim. Brenner need not use Odoo's models, but its native audit/receipt must be real. S08 has one logical payment decision and one payment; repeated checkpoints resolve to the same decision/audit correlation. Retain chain, issuers, permissions, verdict, failed constraint, all attempts and final outcome in original private exports.

C/D provide the native extraction required by this bridge now. E/A assemble it. Full auditor UI and polished user-facing W8 export remain separate cards; they are not prerequisites for extracting genuine evidence or reasons to fabricate it in the bridge.

## 9 Brenner boundary and issuance

D supplies `/order/accept` and `/remittance`, its independently configured verifier, authenticated/appropriately restricted setup/state/audit reads, and payload helpers. A's `vendor_request` delegates to D's mapper. Do not freeze a second incompatible vendor payload shape in this document: D documents the implemented request fields and provides a tested mapper accepting `(action, binding, proposal, chain)`.

Required mapping semantics:

- Resolve actual namespace-scoped offer/order/bill/payment references, not template IDs or predicted payment IDs. Include every runtime field the real receiver requires using additive private binding fields where necessary.
- `accept` can be constructed after Odoo denies; S02/S07 must submit the same proposed price and identical chain for an independent negative test. Request construction must not require an accepted buyer amendment.
- Derive/validate vendor, customer, quantity, product, offer price, currency, total and signed baseline against trusted supplier state/verified claims. No caller `allow`, percentage or amount claim can replace receiver calculations.
- `remit` references an observed actual payment and accepted supplier order. Supply inherited price/baseline constraints and the bill/journal fields required by d3. Permission to submit remittance is not cryptographic proof that an Odoo payment committed; the integrated test checks actual buyer state too.
- Keep operations `vendor_order:submit` and `vendor_remittance:send`. Use the same root+d1 bytes at PO amendment/vendor order and the same full chain at payment/remittance. The transport URL and evaluator audience are different configuration concepts.
- The current vendor HTTP client sends `X-PortAuth-Chain` and `Idempotency-Key`, not a separate vendor bearer token. If D requires transport authentication, A/D must add configured headers and tests to `LiveBackend` together; a JSON mapper alone cannot add transport headers. A body presenter string is never sufficient authentication. D binds the presented leaf to the server's expected caller/operation and performs full verification.
- Success/expected policy denial must fit the existing client's accepted 200/201/403 path with genuine native evidence. A 400, 409, 503, transport timeout or generic error fails the scenario; it is not reclassified as an expected denial. D/C expose real reason/state reads for `resolve_action`.

The vendor order stub is reachable only through the receiver. It durably deduplicates the forwarded key/request so lost internal responses do not duplicate orders. A bypass request creates zero accepted orders. Only Caldwell roots are allowed. Delegated public keys may verify child links but must not admit an unrelated/agent-issued root. Matching an unverified issuer string is insufficient.

### Two receiver issuance

D's setup helper issues roots only after B has actual PO/line IDs. It returns a root naming both actual evaluator IDs from preflight; descendants preserve its audience array. Preserve existing single-audience development issuance separately.

The pinned issuer accepts a single audience string. D must implement and prove a compatible two-audience issuance/storage/introspection path; merely re-signing an unrecorded root may make it inactive under revocation checks. Do not disable audience/revocation checks or silently run only one receiver. Missing multi-audience support fails preflight.

D proves identical chains are accepted by the two independent engines, unrelated issuer/expiry/tampering fail for the actual reason, and root revocation works under the documented configuration. S03's unknown root has the same authority/bindings but a separate issuer/signing key, with discoverable public material without trusted-root admission. Preserve the existing documented limitations of delegated child introspection.

## 10 Runner wiring and compatibility tests

E reuses the current commands:

```bash
python3 -m simulation.validate
source .portauth/keys.env
export PORTAUTH_SIMULATION_BRIDGE=simulation.wbs_bridge
python3 -m simulation.run --suite demo --watch --pace 1
python3 -m simulation.run --suite full
python3 -m simulation.tests.test_live_simulation
```

Do not invent a required `--mode buyer|both` flag or second presentation runner. Current exit codes remain 0 for all selected cases passing, 1 for scenario/assertion failures, 2 for startup/preflight failures, and 130 for interruption. The localhost timeline is presentation-only and cannot serve private bindings/evidence. A test-only service double never becomes a runtime fallback.

E combines real services, setup, JWKS readiness and bridge configuration. No four-agent Compose overlay is required. D supplies the vendor overlay; B/C supply required addon/setup changes. Preserve unrelated development volumes and canonical records. Do not expose issuer/admin credentials to runtime role actions.

| Boundary test | Owners | Required proof |
|---|---|---|
| Script handoff | A/E | Correct outgoing signer/leaf; d1/d2/d3 narrowing; no downstream actions after denial, rollback or uncertainty |
| Six-function bridge | A plus B/C/D | Exact schemas; real capability checks; real provider calls; no verdict/business-state prediction |
| Isolated seed | B/D/A | Actual mapped IDs, matching unpaid draft bill, separate namespaces, no reset baseline |
| Bill guard | B/A | Correct bill posts; wrong PO/vendor/bill/currency/state denied with unchanged business data |
| Payment guard | B/C/A | BNK1/full bill succeeds; BNK2, over cap and expired d3 denied; exact bill enforced |
| Native resolution/export | C/D/A | Correct local vs engine IDs, real outcomes, one normalized logical entry, genuine Odoo attempts |
| Retry/rollback/concurrency | C/B/E | Surviving evidence; one logical action across retries; ten same-key requests cannot duplicate committed work |
| Repeated payment | A/B/C/E | Same wizard/key/chain and native IDs; one payment and logical payment decision; unchanged business state on replay |
| Vendor and trust | D/A/E | 4.9% permitted; 7.8%/unknown issuer/tampered/expired denied; isolation and actual independent verifier |
| Full simulation | All, E leads | Real S01–S08 results and native evidence; no silent mock or skipped missing capability |

PR #9's eight scenarios are not the entire W10.2 requirement. E also integrates the existing WBS deny fixtures into named live boundary tests to meet the at-least-ten criterion. Existing unit/contract tests and timeline checks remain; passing them alone does not close live WBS acceptance.

## 11 Instructions for coding agents and merge order

1. Read this revision, `simulation/INTEGRATION.md`, `simulation/README.md`, relevant WBS cards, and your owner modules. Preserve existing working simulation code instead of rebuilding it.
2. PR #9 was still draft at the recorded revision. Coordinate its review/merge as the shared foundation. Do not assume a plain main checkout contains it. If work begins earlier, agree an explicit stacked branch/base; do not copy the whole simulation into five unrelated PRs.
3. Implement only your producer surfaces and relevant tests. A owns bridge composition; B/C/D supply documented helpers; E owns real integrated acceptance and presentation wiring. Use contract-faithful doubles while dependencies are unmerged and list them in the PR.
4. Coordinate shared schema/signature/profile changes with the consumer owner and update this document, `simulation/INTEGRATION.md` and tests together. Keep legacy root/profile tools usable where specified.
5. B/C/D can complete component PRs independently. A completes live bridge integration against them. E completes full-stack acceptance last, rebasing/retesting actual merged components. Scenario success is not inferred from mocks or HTTP success.
6. Do not merge without review, add authorization bypass flags, grant business actions to the setup administrator, manufacture IDs/state, or disguise outages as expected denials. No PR is marked complete merely because the draft simulation exists.

### Repository references

- `simulation/INTEGRATION.md` — existing six-function bridge schemas
- `simulation/task.py` and `simulation/run.py` — keys, handoffs, stop conditions and runner
- `simulation/clients.py` — actual JSON-2/vendor HTTP requests and result types
- `simulation/buyer/` — deterministic buyer roles to reuse
- `simulation/seed.py`, `report.py`, `data/` — binding validation, native assertions and fixture semantics
- `portauth_chain/wallet.py`, `delegator.py`, `profiles.py` — signing ownership and credential profiles
- `portauth_chain/authorization.py` — verifier contract; its `decision_id` is an engine ID
- `custom_addons/portauth_odoo/guard.py` and PO model — existing receiver enforcement
- `BASELINE.md` — pinned audience, issuer and revocation limitations
