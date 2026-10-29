# Integration review: PRs #10–#14

> Historical review/handoff. Its remaining W9.4/Vendor blockers have since been
> implemented and tested. The current design is [shared-chain lifecycle](shared-chain-lifecycle.md);
> current acceptance evidence is [completion review](cross-company-completion-review.md).
> Statements below describe the earlier component-review state.


Reviewed 2026-10-29. No GitHub PR has been merged by this review.

## Result

The implemented components pass the local integration checks listed below after the fixes in this review. **Full two-company acceptance remains blocked**: PR #13 deliberately leaves W9.4 incomplete, and the production Vendor provider is absent. Do not interpret the passing component suites as a passing S01–S08 run.

## PR status and dependencies

| PR | Changes from this review | Validation | Remaining condition |
|---|---|---|---|
| [#10](https://github.com/Anuj-Aed/kyndryl-f26-capstone/pull/10) — scripts/bridge | Accept a real `replayed` attempt while preserving the logical committed outcome and requiring an earlier committed attempt. Document the actual Evidence provider. | 103 standalone simulation tests. | Still draft. Full bridge needs the Vendor provider/W9.4 below. |
| [#11](https://github.com/Anuj-Aed/kyndryl-f26-capstone/pull/11) — evidence/idempotency | Shared execution gate, atomic business receipts, transaction locks, crash recovery, presenter-scoped keys, retry reauthorization, per-attempt audit retention, real native Evidence provider/API. Bring stale simulation ancestry onto current main. | 141 Python tests, 58 simulation tests, 53 standalone Odoo tests. | Target main; merge before Finance. Namespace-based simulation reads require Finance's scenario model. |
| [#12](https://github.com/Anuj-Aed/kyndryl-f26-capstone/pull/12) — finance | Integrate updated #10/#11. Fail closed without the shared gate; enforce AP/Payments stages; check receipt support; test real gate replay and namespace-scoped native evidence. Preserve both owners' manifests, ACLs and test imports. | 151 Python tests, 124 simulation tests, 129 standalone Odoo tests. Real signed Caldwell finance paths also pass. | Includes the #10/#11 dependencies; review/merge them first. |
| [#13](https://github.com/Anuj-Aed/kyndryl-f26-capstone/pull/13) — Brenner | Derive remittance `billId` from the observed payment and evaluate the vendor-bill payment resource. Preserve bill-binding denial diagnostics. | 164 Python tests. Nine HTTP receiver cases against its independent real PortAuth engine. | **W9.4 remains partial**; live cases use single-audience credentials and do not prove shared delegated-chain portability. |
| [#14](https://github.com/Anuj-Aed/kyndryl-f26-capstone/pull/14) — CI | Support Brenner's third PortAuth Dockerfile and conventional `Dockerfile` names. Obtain a genuinely issuer-signed wrong-audience root. Check oversized headers at Odoo ingress. Include all four updated component branches and resolve README conflicts so CI tests their combined tree. | Final combined tree: 185 Python tests, 124 simulation tests, pin policy. Live four-link allow and all 13 denial fixtures pass at their intended boundaries. | Hosted CI must run on the updated heads. Full two-company acceptance is still blocked below. |

The feature-branch integration commits do not merge anything into `main`. Once the remaining shared-chain work is accepted, the intended merge order is #10, #11, #12, #13, #14. #14 contains the tested combined state so its CI can run before those merges; its diff will shrink as its component dependencies reach main.

## Findings fixed

1. **Finance and evidence did not share an execution gate.** Finance expected `guard.execute_authorized`, but Evidence supplied only authorization/remember hooks. A repeated payment reached already-paid state checks. The shared gate now handles replay/conflicts before mutable business checks, requires one live authorization for a new execution, and persists the action's JSON result.
2. **The receipt was not atomic with the business mutation.** A postcommit callback alone leaves a process-crash window. A private receipt row now commits on the business cursor. Lost commit callbacks recover from that receipt; lost rollback callbacks recover only after the transaction's advisory lock releases and no committed receipt exists. Receipts use plain internal IDs rather than foreign keys into independently committed evidence, avoiding Odoo repeatable-read snapshot failures.
3. **Rollback retries reused an earlier permit.** Retries now rebuild trusted state and reauthorize, so expiry/revocation changes can deny the new attempt. Every attempt retains its engine audit/response, written atomically with the logical authorization result.
4. **Idempotency keys were globally unique across presenters.** Odoo now scopes uniqueness and lookup to the trusted presenter within its receiver database. Namespace exports also verify the actual resource and stage principal.
5. **The bridge rejected genuine replay evidence.** The logical action remains `committed`; its second attempt is `replayed`. The bridge preserves both facts and rejects a replay with no prior committed attempt.
6. **The production Evidence adapter was missing.** `simulation.evidence_provider` now performs authenticated native reads, counts and private exports through administrator-only namespace APIs. HTTP success bodies do not prove authorization or commit.
7. **AP could execute its broader parent payment grant directly.** AP retains the permission necessary to delegate d3, but Odoo's execution gate requires the trusted Payments principal to perform payment. The engine still verifies subject binding, constraints and the chain.
8. **Brenner remittance omitted the exact bill constraint context and used the PO resource.** It now derives `billId` from the observed payment and evaluates `/vendor-bills/{bill-id}/payments`.
9. **The pin checker failed with the third PortAuth Dockerfile and skipped files named `Dockerfile`.** It now checks both filename forms and the revision labels of all source-consuming Dockerfiles.
10. **Two live denial fixtures exercised the wrong boundary.** Re-signing the root with an offline fixture key caused `signature_invalid` before audience checking. The test now obtains a fresh registered issuer-signed wrong-audience root. The 32 KiB header limit is checked over real Odoo ingress, with its exact refusal, rather than expecting an engine audit record for a request the engine should never receive.
11. **The branch combination conflicted in manifests, ACLs, test imports and READMEs.** The updated dependent branches preserve all owners' registrations/documentation and current simulation code. #11's stale simulation base is replaced with current-main ancestry without force-pushing history.

## Local checks and limits

- Pinned Odoo 19 with real PostgreSQL: #11 standalone 53/53 tests; #12 standalone 129/129 tests. These include business rollback, lost callbacks, concurrent ownership, changed presenter/key scope, retry expiry, native audit correlation, payment replay, AP bypass denial and namespace/auditor access checks.
- Upgrade from the original PR #11 addon to the revised addon: existing decision/audit/business-result data survives; the old global unique constraint becomes `(presenter_id, idempotency_key)`, and inserting the same key under a second presenter succeeds.
- Final combined source tree: 185/185 Python tests and 124/124 simulation tests; fixture smoke and pin checks pass. The fixture smoke is explicitly offline.
- Live Caldwell paths: S01, S02, S04, S05, S06, S07 and S08 use fresh isolated namespaces, real issuer-signed roots, real delegated signatures, authenticated role JSON-2 calls, the real PortAuth engine, persisted finance snapshots and native evidence exports. S08 keeps one payment and one logical payment decision, with committed/replayed attempts and unchanged native IDs. These checks cover **Caldwell only**.
- Live Brenner: nine HTTP cases against a separate engine/database, including permit, expiry, tampering, wrong audience, wrong presenter, insufficient permission, revoked root, reachable unknown issuer and remittance. These use single-audience credentials.
- Live chain smoke: one four-link allow, twelve engine denial cases and one oversized-header Odoo ingress denial. Signed PO mutation/denial tests and a real engine outage/recovery check also pass.
- The local environment used cached images of the pinned PortAuth revision `53328ce3a28e958316da378c9d97dbccdb974234`. Brenner's independent engine ran the same pinned verifier source with its own database and strict revocation settings. The receiver HTTP test ran as a local process; a new Brenner receiver image build is not claimed.
- Hosted GitHub CI results were not inspected: the connected code-review tool required GitHub sign-in. Local results above are independent of hosted CI status. Windows/Linux/macOS Actions matrices are not claimed to have passed here.
- The full production bridge and full two-company S01–S08 suite have **not** passed.

## Remaining integration blocker: W9.4 and Vendor composition

PR #13's shared-dependency document accurately identifies functionality still absent:

1. The pinned issuer accepts a single audience string. The simulation needs a genuinely issued, persisted, revocation-compatible root naming both actual receiver audiences. Re-signing edited claims locally is not sufficient.
2. Agent issuer identities such as `agent:buyer-ap` have no authoritative delegated-credential introspection endpoint/registration lifecycle. Brenner's strict revocation mode cannot accept the full script-minted chain until this is implemented. Do not use fail-open settings, skipped revocation, or an always-active service as a substitute.
3. `brenner.integration` provides supplier-side helpers, not the complete `simulation/PROVIDERS.md` Vendor interface. A production adapter still needs verified `preflight`, isolated `prepare`/root issuance, the actual observed Odoo payment-to-remittance binding, and normalized scoped native resolution/export.
4. After these are complete, run the full simulation with both real receivers. Prove unchanged root+d1 bytes at PO amendment/order acceptance, unchanged full-chain bytes at payment/remittance, all S01–S08 persisted outcomes, and wrong-audience/revoked-child/introspection-outage refusals. Add that acceptance run to the integration CI job.

These are unfinished shared capabilities, not failures that the review masks with test doubles. The remaining work is described in [the W9 handoff](brenner-shared-dependencies.md) and [provider contract](../simulation/PROVIDERS.md).
