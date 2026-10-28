# Two-company MVP simulation — proposed design

Status: **Approved design.** See [README.md](README.md) for implemented commands,
live progress features, validation, and current WBS integration prerequisites.

The simulation assumes WBS 1–12 are complete. Its job is to exercise those
features with deterministic company behavior and believable, consistent data.
It makes zero LLM calls. Authorization, business writes, receiver trust,
idempotency, and evidence remain responsibilities of the implemented services.

## 1. Companies and business story

Use the WBS company names rather than introducing another pair of companies:

| Company | Role | Business context | Counterparty reference |
| --- | --- | --- | --- |
| Caldwell Business Services | Buyer | Equipping a new 100-person office | Brenner is approved vendor `V-VENDOR` |
| Brenner Office Supply | Supplier | Selling office peripherals to business customers | Caldwell is customer `C-CALDWELL` |

Both are fictional demo companies. Contacts use `example.test`; delivery
locations are fictional labels. There are no real accounts or bank details.

Caldwell has a draft order for 100 standard USB keyboards at $50.00 each.
Brenner has no stock of that model and offers an ergonomic keyboard at $52.45,
with 250 units available and seven-day delivery. Caldwell requires USB,
English, and full-size keyboards; either layout is acceptable. A second offer
at $53.90 supplies the 7.8% denial case.

| Quantity | Original unit price | Proposed unit price | Increase | Original total | Proposed total |
| --- | --- | --- | --- | --- | --- |
| 100 | $50.00 | $52.45 | 4.9% | $5,000.00 | $5,245.00 |
| 100 | $50.00 | $53.90 | 7.8% | $5,000.00 | $5,390.00 |
| 160 | $50.00 | $52.45 | 4.9% | $8,000.00 | $8,392.00 |

The 160-unit template isolates the $8,000 payment cap while remaining under
the $12,000 order/bill cap. Every scenario gets its own inventory allocation.
All examples explicitly use USD, zero taxes, zero freight, no discounts, and
payment on invoice. These are synthetic demo settings.

## 2. Runtime design

Four buyer role scripts and one supplier behavior script run as deterministic
state machines. They use the WBS client, wallet, delegator, handoff, and receiver
interfaces. They do not implement another credential verifier or another vendor
receiver. Role modules can run behind the existing `POST /task` services; a
shared process is sufficient for a laptop demo, with a separate context and
credential store for each role.

| Module | Behavior | Authority |
| --- | --- | --- |
| `buyer/coordinator.py` | Read the fixture message, issue the procurement task, mint d1 | Root; performs no Odoo business writes |
| `buyer/procurement.py` | Map the message to an offer, check product suitability, request PO amendment and vendor acceptance, mint d2, hand off | Procurement leaf d1 |
| `buyer/accounts_payable.py` | Locate the exact linked draft bill, check it against the accepted order, request posting, mint d3, hand off | AP leaf d2 |
| `buyer/payments.py` | Register payment for that bill and send remittance to Brenner | Payments leaf d3 |
| `supplier/sales.py` | Select the configured stock-backed offer, emit the fixture message, and prepare the matching invoice data | Supplier-owned fixture/state access; no Caldwell credentials |
| `supplier/receivables.py` | Observe accepted order/remittance records and report the supplier's final ledger state | Supplier-owned read access |
| `run.py` | Select the case, start tasks, coordinate controlled negative probes, collect results | Coordination only; no runtime admin business writes |

The supplier modules represent departments within Brenner, not additional
credential-delegation chains. Caldwell's agents present their own chains to
the existing Brenner receiver. Brenner independently decides whether Caldwell
may place an order or submit remittance.

Supplier offers/messages are business proposals, not authorization grants.
Each party reads its own fixtures. Shared files contain only company/product
identity mappings. Buyer policy data never enters a supplier task, and supplier
inventory/cost data never enters a buyer task except through an explicit offer.

## 3. Successful run

1. **Preflight:** Validate CSVs and check that all required WBS services and
   interfaces are available. Missing functionality fails the run explicitly;
   there is no simulated authorization or payment fallback.
2. **Prepare:** Through the existing administrative seed interface, create an
   isolated run namespace with a draft RFQ, one line, one matching draft bill,
   two bank journals, the four role accounts, and stock/offer state. The draft
   bill is linked to the same PO and vendor and already reflects the selected
   offer, as a controlled supplier invoice fixture. It starts unposted and
   unpaid. Setup follows the WBS seed/lifecycle contract; runtime scripts do
   not gain permission to create or edit bills. No physical receipt workflow
   or additional three-way-matching feature is required by this simulation.
3. **Bind credentials:** Resolve actual Odoo IDs, PO reference, and currency;
   issue a fresh root bound to that run's original $50.00 unit price. Use the
   completed W9.4 issuance path to name both receiver audiences. Preserve the
   signed authorization context through every delegation.
4. **Offer:** Brenner's sales script publishes offer `Q-049` and a templated
   email. The isolated W3.4 email-to-product function maps its offer/SKU fields
   deterministically, with no language model or free-form interpretation.
5. **Delegate:** Coordinator mints d1 and hands the task to procurement.
6. **Amend:** Procurement requests `purchase.order.line.write` with d1. Odoo
   derives trusted context, verifies the chain through PortAuth, and persists
   the ergonomic product and $52.45 price only after an explicit permit.
7. **Submit:** Procurement presents the **same root+d1 chain** to Brenner's
   `POST /order/accept`. The receiver derives/validates its context against the
   identified offer and order, including quantity, currency, signed baseline,
   percentage increase, and total; it does not trust a caller's claimed
   percentage or amount. Its verifier accepts the authorized order, then the
   isolated order stub records acceptance. This is an order authorization
   demonstration, not a claim that a new Odoo PO-confirmation guard exists.
8. **Post:** Procurement mints d2 and hands the exact bill reference to AP.
   AP reads the accepted order and matching bill, checks their consistency,
   and requests `account.move.action_post`. The protected adapter enforces
   the PO/vendor/amount/window rules before posting the $5,245.00 bill.
9. **Pay:** AP mints d3 and hands off. Payments requests
   `account.payment.register.action_create_payments` using `BNK1` within the
   30-minute window. It verifies the persisted payment result, then presents
   the same full four-credential chain to `POST /remittance`. Remittance
   carries the actual bill/payment references and amount.
10. **Verify and export:** Read final Odoo and supplier state, collect native
    decision/attempt and engine audit evidence, and write a run report. A
    permitted action that rolled back is not reported as a completed purchase.

Expected business result: one accepted supplier order, one posted bill for
$5,245.00, one registered payment for $5,245.00, and one accepted remittance.
This is an Odoo payment registration demonstration; no real bank transfer occurs.

## 4. Proposed folder structure

```text
simulation/
  README.md                         # This design, then setup/demo instructions
  __init__.py
  run.py                            # Scenario runner and terminal summary
  seed.py                           # CSV -> existing WBS administrative seed API
  validate.py                       # CSV schema and cross-file checks
  report.py                         # Native evidence collection and assertions
  clients.py                        # Thin wrappers around existing WBS clients
  buyer/
    __init__.py
    coordinator.py
    procurement.py
    accounts_payable.py
    payments.py
  supplier/
    __init__.py
    sales.py
    receivables.py
  data/
    shared/companies.csv
    shared/products.csv
    buyer/orders.csv
    buyer/bills.csv
    buyer/journals.csv
    buyer/policies.csv
    supplier/catalog.csv
    supplier/offers.csv
    supplier/messages.csv
    scenarios.csv
    expectations.csv
  tests/
    __init__.py
    test_fixtures.py
    test_scenarios.py
    test_live_simulation.py
```

Generated state, secrets, and reports live under the already ignored
`.portauth/simulation/<run-id>/`, outside committed fixture data. The run
manifest maps stable CSV references to actual service IDs and records the
dataset hash and scenario, so a report identifies precisely what was run.

## 5. CSV contract and sample data

CSV format: UTF-8 with one header row; identifiers are strings; money is an
explicit decimal string parsed with `Decimal`; quantities are positive
integers. Booleans are `true`/`false`. Lead times and credential windows are
relative durations. Live credentials use actual UTC time, retaining the WBS
Friday 17:00 America/Chicago root expiry. Runs do not change system clocks.

| File | Columns | Initial contents |
| --- | --- | --- |
| `shared/companies.csv` | `company_id,name,role,currency,counterparty_ref,email,location` | Caldwell and Brenner; reciprocal customer/vendor refs |
| `shared/products.csv` | `product_ref,supplier_sku,name,uom,layout,connection,color,language,size` | Standard and ergonomic models; five explicit attributes each |
| `buyer/orders.csv` | `order_template_id,buyer_id,supplier_id,line_ref,product_ref,quantity,original_unit_price,currency,tax_pct,freight,delivery_days` | `ORDER-100` and `ORDER-160`, both one line at $50.00 |
| `buyer/bills.csv` | `bill_template_id,order_template_id,supplier_invoice_ref,state,payment_terms` | One draft invoice template per order; amounts derive from the chosen offer and quantity |
| `buyer/journals.csv` | `journal_code,name,currency,type` | `BNK1` Operating bank and `BNK2` Secondary bank; both valid Odoo bank journals |
| `buyer/policies.csv` | `policy_id,vendor_ref,currency,action_cap,max_price_increase_pct,payment_cap,allowed_journal,payment_window_minutes,required_connection,required_language,required_size` | One row reflecting the WBS limits and product requirements |
| `supplier/catalog.csv` | `supplier_id,supplier_sku,product_ref,stock_qty,unit_price,currency,lead_time_days` | Standard: 0 available at $50.00; ergonomic: 250 available at $52.45 |
| `supplier/offers.csv` | `offer_id,supplier_id,customer_ref,original_sku,substitute_sku,unit_price,currency,lead_time_days,valid_for_minutes` | Two explicit quote snapshots, `Q-049` and `Q-078`; snapshot price overrides catalog price for that quote |
| `supplier/messages.csv` | `message_id,offer_id,from_email,to_email,subject,body_template` | One structured fixture email for each offer |
| `scenarios.csv` | `scenario_id,description,order_template_id,offer_id,journal_code,credential_case,probe_mode` | Eight cases defined below; no expected verdicts in actor input |
| `expectations.csv` | `scenario_id,checkpoint,expected_status,expected_constraint,expected_order_count,expected_posted_bill_count,expected_payment_count,expected_remittance_count` | One assertion per checkpoint; read only by the report/test layer |

`counterparty_ref` identifies the company in the other party's records:
Brenner's row carries `V-VENDOR`, Caldwell's carries `C-CALDWELL`. Actual Odoo
integer IDs are never hard-coded into these files. `line_ref` is a template
identifier, not the numeric ID signed into a runtime chain.

Representative rows to approve:

```csv
product_ref,supplier_sku,name,uom,layout,connection,color,language,size
KEYBOARD-STANDARD,BR-KB-100,Standard keyboard,Units,Standard,USB,Black,English,Full-size
KEYBOARD-ERGONOMIC,BR-KB-200,Ergonomic keyboard,Units,Ergonomic,USB,Black,English,Full-size
```

```csv
order_template_id,buyer_id,supplier_id,line_ref,product_ref,quantity,original_unit_price,currency,tax_pct,freight,delivery_days
ORDER-100,CALDWELL,BRENNER,LINE-1,KEYBOARD-STANDARD,100,50.00,USD,0.00,0.00,7
ORDER-160,CALDWELL,BRENNER,LINE-1,KEYBOARD-STANDARD,160,50.00,USD,0.00,0.00,7
```

```csv
policy_id,vendor_ref,currency,action_cap,max_price_increase_pct,payment_cap,allowed_journal,payment_window_minutes,required_connection,required_language,required_size
POLICY-1,V-VENDOR,USD,12000.00,5.00,8000.00,BNK1,30,USB,English,Full-size
```

```csv
offer_id,supplier_id,customer_ref,original_sku,substitute_sku,unit_price,currency,lead_time_days,valid_for_minutes
Q-049,BRENNER,C-CALDWELL,BR-KB-100,BR-KB-200,52.45,USD,7,60
Q-078,BRENNER,C-CALDWELL,BR-KB-100,BR-KB-200,53.90,USD,7,60
```

Messages use a fixed template such as: "The standard keyboard is unavailable.
Offer {offer_id}: {quantity} ergonomic USB keyboards at USD {unit_price} each,
delivery in {lead_time_days} days." The parser reads structured offer fields;
the prose is for a reviewer watching the demo.

Validation checks unique IDs, foreign keys, reciprocal company references,
SKU mappings, stock sufficiency, offer validity, currency consistency,
allowed product attributes, journal existence, and exact decimal arithmetic.
Expected policy violations are valid fixtures: validation must allow `Q-078`
and `BNK2` to reach the receivers. It must not turn their expected denials
into a local rejection that bypasses PortAuth.

## 6. Scenario suite

The default demo runs S01–S04 and targets a presentation of less than ten
minutes. The full suite adds S05–S08. Every scenario uses fresh business
records and credentials; data from a preceding success cannot hide a denial.

| ID | Case | Variation | Required observations |
| --- | --- | --- | --- |
| S01 | Successful purchase | `ORDER-100`, `Q-049`, `BNK1`, valid chain | PO write and order acceptance both permit the identical root+d1 chain; bill posts; payment and remittance permit the identical full chain; final counts 1/1/1/1 |
| S02 | Price increase denied at both receivers | `ORDER-100`, `Q-078`, valid chain | Odoo denies 7.8% and preserves $50.00/original product; Brenner independently denies the matching 7.8% order probe; no acceptance, bill posting, payment, or remittance |
| S03 | Unknown issuer at Brenner | `ORDER-100`, `Q-049`, separately signed unknown-root chain | Brenner denies untrusted root issuer; accepted-order count stays zero |
| S04 | Wrong payment journal | `ORDER-100`, `Q-049`, `BNK2`, otherwise valid | PO/order/bill succeed; payment denied on `journalCode`; bill remains unpaid, no payment or remittance |
| S05 | Payment amount cap | `ORDER-160`, `Q-049`, `BNK1`, valid chain | $8,392.00 order and bill permitted under $12,000; payment denied on `amount` above $8,000; no payment or remittance |
| S06 | Expired payment credential | Successful S01 setup through bill, expired d3 | Payment denied for expiry; posted bill remains unpaid; no remittance |
| S07 | Tampered credential | `ORDER-100`, `Q-049`, altered d1 signature | Both Odoo and Brenner reject; business state remains unchanged |
| S08 | Repeated payment request | S01 through bill, same payment request/key repeated | Exactly one logical payment decision, one business payment, one remittance; attempts/reuse agree with the WBS idempotency contract |

S02 and S07 deliberately send the supplier probe even after the buyer rejects
the request. This is a named negative-test action, not the normal business
handoff. A denied procurement action otherwise stops AP and Payments. The
probe uses the same candidate price and chain at each receiver, not an
accepted baseline order or a fabricated supplier success.

The product suitability check accepts both quote variants. Only the protected
receivers decide whether the 4.9% or 7.8% price is authorized. For S04 the
payment role submits the configured valid-but-unapproved journal so the
adapter can prove enforcement. Negative cases are explicit runner modes.

S03 uses an internally consistent chain signed by an ephemeral untrusted root,
with usable public key discovery so failure is attributable to root trust.
It never adds that issuer to Brenner's trust list. S06 backdates only d3's
timestamps consistently within its parent window; it does not wait 30 minutes
or change clocks. S07 modifies credential signature bytes while leaving the
business proposal valid.

S08 checks both decision uniqueness and actual financial state. One decision
row alone does not prove that a duplicate payment was prevented. A violated
runtime guarantee fails the simulation rather than being patched over in the
runner. Concurrent requests and forced rollback/retry remain existing WBS
acceptance tests, reused during validation rather than duplicated here.

## 7. State, evidence, and repeatability

- **Run boundaries:** Each invocation creates a unique run ID. Each case gets
  separate PO, bill, supplier order, and inventory state. `--run-id` names an
  unused namespace; reusing an existing namespace fails rather than reseeding
  the original price or silently replaying a partially completed purchase.
- **Idempotency:** Derive keys from run, scenario, receiver, operation, and
  logical-action sequence. Transport retries reuse a key; a new intended
  amendment gets a new key. A changed payload never reuses an earlier key.
- **State progression:** Normal flow is offer -> PO amended -> supplier order
  accepted -> bill posted -> payment registered -> remittance accepted.
  A failed step stops subsequent business actions. Payment failure leaves
  the accepted order and posted bill visible as an unresolved transaction.
- **Uncertain outcomes:** On a timeout after submission, look up native state
  and evidence using the same logical key. Do not assume failure and create a
  second financial action. Remittance failure after payment is reported as
  paid/remittance-pending and retried independently with its original key.
- **Baseline:** Seed once and mint once per scenario. The signed $50.00
  baseline persists through every amendment and delegation. Never issue a
  fresh baseline between amendments of one scenario.
- **Time:** Fixtures store relative durations. Preflight refuses a normal run
  whose remaining root validity cannot cover the configured run budget.
- **Isolation:** Setup uses the development seed identity; runtime roles use
  their own API keys and wallets. Administrative fixture preparation is logged
  separately from protected business actions. Credentials and API keys stay
  in owner-only runtime files and are absent from ordinary console logs.
- **Repeatability:** Deterministic inputs produce the same business outcomes;
  timestamps, signed token IDs, audit IDs, and run IDs naturally differ.
- **Retention:** Keep completed run records and reports for review. Any later
  cleanup targets an explicit simulation namespace only; never wipe shared
  database volumes as part of a demo run.

Proposed generated artifacts:

| Artifact | Contents |
| --- | --- |
| `manifest.json` | Run/scenario IDs, fixture hashes, actual record mapping, timestamps, service versions |
| `events.jsonl` | Role, receiver, action, correlation/key, returned decision ID, result, latency; no credentials |
| `evidence/` | Native Odoo decision/attempt exports and retrievable verifier audit records, including the second receiver |
| `results.csv` | Scenario/checkpoint, expected vs actual status, constraint, business counts, pass/fail, decision/audit references |
| `summary.md` | Human-readable final state, failures, and evidence links |

Keep local Odoo decision IDs and engine audit IDs as distinct fields and link
them where the service supplies a relationship. Never manufacture evidence
for local failures or an unavailable verifier. Native evidence exports may
contain credential chains under W8.2; retain those exports as restricted runtime
artifacts rather than including them in the ordinary report or source control.
An expected denial passes only when its reason and unchanged business state
match the scenario. An unrelated HTTP error is a test failure.

Example terminal output, using placeholders for real returned identifiers:

```text
S01 PO amendment       PERMIT  increase=4.9%  total=5245.00  decision=<returned-id>
S01 Brenner acceptance PERMIT  accepted_orders=1            audit=<returned-id>
S01 Bill posting       PERMIT  posted=5245.00               decision=<returned-id>
S01 Payment            PERMIT  paid=5245.00 journal=BNK1     decision=<returned-id>
S01 Remittance         PERMIT  remittances=1                audit=<returned-id>
S02 PO amendment       DENY    constraint=priceIncreasePct   decision=<returned-id>
S02 Brenner acceptance DENY    constraint=priceIncreasePct   audit=<returned-id>
S03 Brenner acceptance DENY    untrusted root issuer        audit=<returned-id>
S04 Payment            DENY    constraint=journalCode        decision=<returned-id>
RESULT 4/4 scenarios passed; native evidence and final state verified
```

## 8. Proposed commands

Run from the repository root after the completed WBS stack is ready:

```bash
# Validate fixtures without writing to either company.
.venv/bin/python -m simulation.validate

# Seed and execute the four presentation cases, then export results.
.venv/bin/python -m simulation.run --suite demo

# Execute one case for a focused walkthrough.
.venv/bin/python -m simulation.run --scenario S02

# Execute all eight cases.
.venv/bin/python -m simulation.run --suite full
```

The runner preflights, seeds once, runs, verifies, and exports in one command,
meeting W3.7's zero-manual-step demo intent. Service URLs, database, and API
credentials come from existing WBS configuration/environment conventions,
not CSVs. The exit code is zero only if all selected scenarios meet their
expected authorization and business-state assertions.

## 9. Implementation and review criteria

After approval:

1. Add the CSV fixtures and validator, including cross-file and arithmetic
   checks. Keep assertions outside role input.
2. Add the administrative seed adapter and runtime record mapping, reusing
   completed WBS lifecycle interfaces and preserving the canonical seed.
3. Add thin role modules and deterministic message mapping, reusing W3 task
   contracts, wallet/delegator, and shared clients. Add only adapters needed
   to connect the fixtures to those interfaces.
4. Add the eight scenarios, native evidence collection, state assertions,
   console output, and report export.
5. Verify fixture failures offline, verify task ordering and stop-on-denial
   behavior with stubbed services, and run all eight scenarios against the
   live completed stack. Re-run relevant existing WBS regression tests.
6. Update setup instructions and the repository README. Create a focused
   `codex/` branch and PR containing only approved simulation work, with the
   tested commands, outputs, and any interface assumptions in the description.

Acceptance requires the default demo to run without manual record edits,
all eight full-suite cases to pass, no LLM calls, no private material in
committed CSVs or reports, real authorization at both receivers, real guarded
Odoo effects, and export-backed final-state assertions.

WBS alignment: W1.4 supplies seeding, W2 supplies credentials, W3 supplies
role/task mechanics, W4–W6 enforce Odoo calls, W7 supplies idempotent evidence,
W8 supplies native export, W9 supplies the Brenner receiver and shared-audience
chain, and W10/W12 supply acceptance and presentation requirements. W11
performance/retry benchmarks remain the existing evaluation harness; this
demo does not replace their required sample counts.

Source for this design: the local `wbs/task-cards.md` and
`wbs/wbs-definition-of-done.md` in the parent course folder, plus the repository
credential, wallet, and guard documentation. The simulation follows the full
WBS contract even where today's checkout is still incomplete. If integration
reveals a missing WBS capability, report it as a dependency rather than silently
implementing an alternate security or accounting mechanism in this folder.
