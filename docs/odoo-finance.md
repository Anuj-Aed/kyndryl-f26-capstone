# Finance seed, bill/payment guards and provider (W1.4, W6.2-W6.4)

`portauth_odoo` seeds the canonical finance scenario, guards vendor-bill posting
and payment registration for agent users, and exposes administrator-only
scenario endpoints that the simulation's Finance provider calls. Human users
retain normal Odoo behavior. The policy for every guarded method is in
[`odoo-policy-map.md`](odoo-policy-map.md); the PO-line guard is in
[`odoo-po-guard.md`](odoo-po-guard.md).

## Canonical seed

```bash
bash scripts/seed_canonical.sh        # PORTAUTH_PYTHON=python on Windows hosts without python3
```

It pipes `scripts/seed_canonical.py` into `odoo shell` in the running `odoo`
container and writes `.portauth/odoo-agents.json` (gitignored, mode 600, never
commit it). The file holds `database`, `setup_key`, `agents` (login,
PortAuth agent id and API key per role) and `records` (vendor, product, PO,
line, bill and journal ids). Rerun is safe: records are find-or-create and the
API keys are replaced with new ones that expire after one day. `setup_key` is
the administrator key the Finance provider needs; role keys never replace it.

The seed creates:

- the vendor `V-VENDOR`, the two keyboards with their five attributes, and
  `PO-1001` (a draft RFQ, 100 keyboards at $50.00);
- one draft vendor bill (`BR-INV-CANONICAL`) linked to that PO line;
- bank journals `BNK1` and `BNK2`;
- four agent users (`portauth-coordinator`, `-procurement`, `-ap`, `-payments`).

The addon needs version 19.0.1.4.0 or later. After pulling this branch, upgrade
an existing database with `-u portauth_odoo` (see `scripts/setup_environment.sh`)
and restart Odoo, or the new model and columns are missing.

## Scenario lifecycle

`portauth.finance.scenario` is an administrator-only model. Its three methods
are what the Finance provider calls over JSON-2:

| Method | Does |
|---|---|
| `prepare_scenario(request)` | Validates the nine-key request, then creates one isolated namespace. |
| `scenario_state(namespace)` | Reads the live PO line, bill and payments. Read-only. |
| `finance_preflight()` | Reports capabilities, audience and versions. Read-only. |

`prepare_scenario` rejects a bad request before it creates anything, and rejects
an existing namespace durably (a unique constraint on the namespace row; deleting
a record never frees the name). For one valid request it creates a vendor partner
with the policy's `V-VENDOR` reference, two products with attributes, the draft
PO `PO-<namespace>`, a draft bill with the same quantity at the offer price
(`$5,245.00`), the request's journals and fresh agent keys named
`PortAuth simulation <namespace>`. It returns exactly `namespace, database,
po_ref, po_id, line_id, bill_id, original_product_id, substitute_product_id,
journal_ids, api_keys`. Namespaces share the vendor reference, so the guards
identify the vendor from the records themselves, never from the reference alone.

`scenario_state` returns `posted_bill_count, payment_count, po_unit_price,
product_ref, bill_total, bill_state, bill_residual, payment_total`, computed
from the live records. At baseline it reads `"50.00"`, `"5245.00"`, `draft` and
zero counts.

### What the pinned image needs

On the pinned Odoo 19 image the generic chart already provides a reconcilable
`Outstanding Payments` account (code 101404, chart template reference
`account_journal_payment_credit_account_id`). `ensure_journal` assigns it to any
outbound payment method line that lacks an account, and creates its own `PAOP1`
account only when the chart has none. `res.company.account_journal_payment_credit_account_id`
does not exist in Odoo 19; do not look for it. Beyond that account, a bank
journal in the company currency and the `payment` module (a manifest dependency,
see below), no extra server setup is needed. Verified: a payment through
`account.payment.register` on `BNK1` posts, reconciles and leaves the PO a draft.

## Bill and payment call paths

```
JSON-2 ingress -> account.move.action_post
               -> guard -> bill_candidate -> authorize() -> PortAuth
               -> authorized_mutation(): normal post -> state check

JSON-2 ingress -> account.payment.register.action_create_payments
               -> guard -> bill_candidate -> authorize() -> PortAuth
               -> authorized_mutation(): normal payment -> state check
```

Both adapters run inside a savepoint, lock the bill, then its PO and lines in
the PO adapter's order, derive the verifier context from the loaded records and
the signed baseline, and call `authorize()` once. Only on explicit allowance do
they open the authorization window and call the normal Odoo method. They then
compare what was persisted with the candidate the engine allowed; any change
refuses with `authorized_state_changed` and rolls back. They never commit and
never `sudo()` business records. Both agent entry points (`account.move.action_post`
and `account.payment.register.action_create_payments`) run with the same
whitelist, `finance_guard.TRUSTED_CONTEXT_KEYS`: only `lang`, `tz` and
`allowed_company_ids` survive from the request context. No RPC flag (for
example `disable_abnormal_invoice_detection`, `skip_account_deprecation_check`,
`move_reverse_cancel` or `dont_redirect_to_payments`) reaches Odoo's posting or
payment code.

The payment wizard's amount and journal are set by the request in an earlier,
unguarded `create` or `write` of the wizard. When payment runs, the adapter
reads them from the wizard record and checks them against the bill before the
verifier sees them.

An agent's `account.move.action_post` passes straight to Odoo's `action_post`,
with no bill checks and no verifier call, while the authorization window is
open. Odoo posts the payment's own journal entry through that method inside the
guarded payment, and that inner post is part of the action the verifier just
allowed. The window is a server-side context variable that only the guarded
adapters set, around the ORM call they have just authorized; no RPC argument,
header or context flag can open it.

Operations and resources: `vendor_bill:post` on `/vendor-bills/{bill-id}`;
`vendor_payment:register` on `/vendor-bills/{bill-id}/payments`. The verifier
context holds `vendorRef`, `amount`, `priceIncreasePct`,
`authorizationContext` (`poId`, `lineId`, `originalPrice`, `currency`) and
`billId`, plus `journalCode` for payment. The d2 credential carries the exact
signed `billId`; d3 inherits it.

Odoo hardcodes no limit or window. It sends the actual amount, journal code,
bill and PO bindings, and the engine applies the limits carried by the presented
chain. Today's d3 profile (`portauth_chain/profiles.py` `d3_claims`) mints a
payment credential with an $8,000 amount cap, a `BNK1` journal list and an
expiry of at most 30 minutes. d2 (AP) retains the payment permission so it can delegate d3, but the shared
execution gate only accepts the trusted AP principal for posting and Payments
principal for paying. AP cannot execute its broader parent grant directly;
PortAuth still verifies the presented chain and subject at each stage.

Refusals raise `AccessError` (HTTP 403) with a bounded message. Every reason
below is raised before the engine is called, except `authorized_state_changed`,
which is raised after an allowed call, once the change has run. Engine denials
also come after the call (see below the table).

| Reason | Meaning |
|---|---|
| `ingress_missing`, `agent_identity_missing` | No captured headers, or the user has no PortAuth agent id. |
| `unsupported_bill_batch`, `unsupported_payment_batch` | More than one bill, or more than one wizard. |
| `unsupported_move_type`, `unsupported_bill_state` | Not a vendor bill, or not draft (post) or posted (payment). |
| `bill_purchase_line_missing` | The bill does not have exactly one product line linked to a PO line. |
| `purchase_order_cancelled`, `vendor_reference_missing` | The PO is cancelled, or the vendor has no reference. |
| `bill_vendor_mismatch`, `bill_company_mismatch`, `bill_currency_mismatch` | The bill disagrees with its PO. |
| `bill_po_mismatch` | Product, UoM, quantity, price, discount, taxes or total differ from the PO line. |
| `bill_binding_missing`, `invalid_authorization_context` | The chain lacks the signed `billId` or the baseline. |
| `bill_already_paid`, `partial_payment_unsupported` | Payment state is not `not_paid`, or the amount is not the full residual. |
| `payment_company_mismatch`, `payment_currency_mismatch`, `payment_vendor_mismatch` | The wizard's company, currency, partner or partner bank differs from the bill. |
| `unsupported_journal` | The journal is not a bank or cash journal. |
| `authorized_state_changed` | After the engine allowed the call: the persisted result differs from what it allowed. |
| `unsupported_post_route` | `account.move._post` outside the window opened after a verified `action_post`. |
| `unsupported_financial_path` | Any other financial method in the next section. |

An engine denial uses the shared denial message (it names the failed constraint,
never a token or response body). The exact `billId` field is included in safe engine-denial diagnostics.

### Alternate paths

An agent that reaches another way to post, pay, reverse or reconcile a bill is
refused as `unsupported_financial_path`, with no verifier call and no change:
`account.move` create/write/unlink, `button_draft`, `button_cancel` and the
outstanding-line methods; `account.move.line` create/write/unlink, `reconcile`
and `remove_move_reconcile`; `account.payment` create/write/unlink and its
post/validate/draft/cancel methods; `account.bank.statement.line` create;
`account.partial.reconcile` and `account.full.reconcile` create/write/unlink;
`account.payment.method.line` create/write/unlink (a method line sets the
outstanding account an authorized payment books to); and `payment.transaction`
create/write/unlink. The last one needed the `payment` module in the manifest
`depends`: a done transaction linked to a bill makes Odoo's own post-processing
post and pay it. `action_validate_moves_with_confirmation`
and the validate wizard end in `_post`, so `unsupported_post_route` closes them.

## Agent rights

All four agent users get `base.group_user` and `portauth_odoo.group_portauth_agent`.

| Role | Extra groups | Can |
|---|---|---|
| coordinator | none (internal user only) | Nothing in purchasing or accounting. |
| procurement | `purchase.group_purchase_user` | Amend PO lines (guarded by the PO adapter). |
| ap | `account.group_account_invoice` | Post the draft bill (guarded). Delegate a payment grant; executing payment directly is refused. |
| payments | `account.group_account_invoice` | Register the payment (guarded). |

`group_account_invoice` can write many accounting models, and the refusals above
are a per-model denylist, not an ingress allowlist. A sweep of every model that
group can create, write or delete found the financial ones listed above. Left
unguarded as configuration risks: `account.cash.rounding` and `ir.default`. A default-deny allowlist at JSON-2
ingress is the better long-term control, but it changes `ingress.py` (W4
owner); it is a recommended follow-up, not part of this work.

## `execute_authorized` and `idempotent_payment`

`finance_guard.execute` requires the shared `guard.execute_authorized` gate.
Missing support fails closed. The gate claims/replays stable requested inputs
before mutable state checks, and requires one real verifier decision inside the
server-created callback. Its receipt commits with the business mutation; see
[evidence lifecycle](evidence-log.md).

The payment fingerprint includes `billId`, `journalId`, `journalCode`, `amount`,
`currency`, `partnerId`, `paymentDate`, `partnerBankId`, and `paymentMethodLineId`.
It excludes wizard ID, observed residual and payment state. An identical
completed request replays; changed semantic inputs conflict.

`finance_preflight` advertises `idempotent_payment` only with the shared gate
and installed decision, attempt and atomic receipt models.

## Provider configuration

The bundled Finance provider is `simulation/finance_provider.py`. It checks the
exact-bill profile, then calls the three scenario methods over JSON-2.

```bash
export PORTAUTH_SIMULATION_FINANCE_PROVIDER=simulation.finance_provider
export PORTAUTH_ODOO_URL=http://127.0.0.1:8069          # default
export PORTAUTH_ODOO_DATABASE=portauth_test             # default
export PORTAUTH_FINANCE_ADMIN_KEY="$(python -c "import json;print(json.load(open('.portauth/odoo-agents.json'))['setup_key'])")"
```

`PORTAUTH_FINANCE_ADMIN_KEY` is required and must be the `setup_key`, not a
role key. Failures raise a bounded `IntegrationError` naming the method and HTTP
status, never a response body or the key. `preflight()` is read-only; `prepare()`
and `snapshot()` implement the contract in `simulation/PROVIDERS.md`.

## Mocked dependencies

- **PortAuth engine** in Odoo tests: `guard.authorize` is patched with `finance_common.engine_double`, following the PO adapter tests. The double decodes the (fake-signed) chain and enforces the amount cap, `priceIncreasePct <= 5`, `journalCode`, exact `billId` and `authorizationContext`, and leaf expiry. The real engine runs only in Person 5's live integration.
- **Shared gate and evidence**: real code from PR #11. The integration regression pays twice through the actual gate and verifies one payment/decision with committed and replayed attempts. A separate fingerprint-focused test retains its recording/replaying double.
- **Evidence and Vendor providers**: `simulation/tests/provider_support.Providers` doubles, used only in the provider composition test.
- **Person 1 bridge**: real code from the stacked base, but unmerged.

## Remaining integration dependencies

- D's vendor provider and two-audience root.
- A's bridge merge.
- E's live S01-S08 run.
- Merge the shared evidence dependency before finance; preserve both finance and evidence ACL/test-import rows.
- The remaining agent rights are a per-model denylist, not an ingress allowlist. A default-deny allowlist in `ingress.py` is the recommended follow-up (W4 owner).

## Tests

```bash
python -m simulation.validate
python -m unittest discover -s simulation/tests -t . -v
python -m unittest discover -s tests -v
bash scripts/test_odoo_module.sh          # Odoo module tests, in a throwaway database copy
```

The integration review report records the actual local checks and remaining two-company acceptance blockers; component checks do not establish full S01–S08 acceptance.
