# Person 2 — Canonical Seed, Bill/Payment Guards, Policy Map and Finance Provider Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver Person 2's producer surfaces for WBS cards W1.4 and W6.2–W6.4. That covers a re-runnable canonical seed, isolated per-namespace buyer setup with a matching unpaid draft bill, actual buyer state reads, guarded `account.move.action_post` and `account.payment.register.action_create_payments`, the exact-bill `d2_claims(..., bill_id=)` profile extension, and the three-row policy map. All of it is exposed to Person 1 through the documented Finance provider (`preflight`/`prepare`/`snapshot`).

**Architecture:** Server-side logic lives in the `portauth_odoo` addon. A new admin-only `portauth.finance.scenario` model exposes seed, state and preflight methods over JSON-2. A new `finance_guard.py` holds the shared bill/PO relationship derivation used by the two new method adapters. The adapters wrap their mutation in a zero-argument callback and route it through Person 3's `guard.execute_authorized` when that helper exists. A thin `simulation/finance_provider.py` calls those JSON-2 methods with a configured setup key, using PR #9's `http_json`. Nothing here changes Person 1's bridge, roles, client, key convention, wizard path or runner.

**Tech Stack:** Odoo 19.0 (pinned image `odoo:19.0@sha256:dd9013e6…`), Python 3 stdlib `unittest`, Odoo `HttpCase`/`TransactionCase`, existing `portauth_chain` and `simulation` packages.

**Spec:** `docs/kyndryl-integration-contracts-v1.md` **version 1.1** (verified: line 3 reads `**Version:** 1.1 — script based simulation revision`). Also read: `simulation/INTEGRATION.md`, `simulation/PROVIDERS.md` (Finance adapter section), `simulation/README.md`, WBS cards W1.4/W6.2/W6.3/W6.4 in `docs/task-cards.md` (gitignored, local working tree of `main`).

## Branch base (decide before Task 1)

- PR #9 **is merged** into `origin/main` (`c1528fa`). However, the v1.1 contract, `simulation/PROVIDERS.md`, `simulation/wbs_bridge.py`, `simulation/tests/provider_support.py` and `seed.validate_buyer_binding` exist only on Person 1's `origin/codex/person1-script-roles-bridge` (`3ffc6e5`, one commit on top of `c1528fa`).
- **Recommended stacked base:** branch `feature/w1.4-w6-finance-guards` from `origin/codex/person1-script-roles-bridge` at `3ffc6e5`. Open the PR with that branch as its base, then retarget it to `main` after Person 1's PR merges. This is the only revision whose contract and bridge this work implements against. Task 8's composition test imports Person 1's `WBSBridge`.
- Alternative, if the team agreed on `main`: branch from `origin/main`. Then drop Task 8 Step 1's `WBSBridge` composition test, and copy the Finance field names from `PROVIDERS.md` into the provider tests as literals.
- Setup: `git fetch origin && git worktree add -b feature/w1.4-w6-finance-guards ../kyndryl-p2 3ffc6e5`. Then `python -m pip install -r requirements.txt`. Then run the baseline `python -m unittest discover -s simulation/tests -t . -v` and `python -m unittest discover -s tests -v`; both should be green before you change anything.
- `gh` is not installed on this machine. Task 9 needs `winget install GitHub.cli` and then `gh auth login`, or the GitHub web compare page.
- Odoo tests need Docker Desktop running, plus a one-time `bash scripts/setup_environment.sh`. The Docker daemon was not running when this plan was written.

## Global Constraints

- Contract version is 1.1; preserve PR #9 wire shapes. Change no shared contract (profile signature, provider fields, snapshot fields, key convention) beyond what §6 already specifies, unless you have first coordinated with the consumer owner and updated the contract doc, `INTEGRATION.md` and the tests together.
- Do not edit Person 1's files: `simulation/wbs_bridge.py`, `simulation/buyer/*`, `simulation/task.py`, `simulation/clients.py`, `simulation/run.py`. Do not edit C-owned `custom_addons/portauth_odoo/guard.py` or pinned `vendor/portauth`.
- Profile signature, exactly: `def d2_claims(d1, now, *, bill_id: str | None = None) -> dict`. The added constraint, exactly: `{"type":"StringPatternConstraint","field":"billId","matchType":"exact","pattern":"<bill id>"}`. d3 inherits it unchanged.
- Preserve the four baseline bindings `authorizationContext.poId`, `.lineId`, `.originalPrice`, `.currency`. d3 keeps its ≤30-minute expiry, its parent-expiry cap, its `amount` cap of 8000 and `journalCode` ∈ `["BNK1"]`. Add no unsigned deadline.
- Operations: `vendor_bill:post`, `vendor_payment:register`. Resources: `/vendor-bills/{bill-id}`, `/vendor-bills/{bill-id}/payments`, built from loaded records.
- Financial verifier context keys: `vendorRef`, `amount`, `priceIncreasePct`, `authorizationContext` {`poId`,`lineId`,`originalPrice`,`currency`}, `billId`, plus `journalCode` for payment. Never put `action` or `resource` inside `context`.
- Adapters must not call `commit()`, must not `sudo()` business records, and must not honour any RPC context flag. The server-configured verifier keeps its 2-second timeout. Human (non-agent) behaviour stays unchanged.
- Finance `prepare` returns exactly `namespace, database, po_ref, po_id, line_id, bill_id, original_product_id, substitute_product_id, journal_ids, api_keys`. It returns no `root`/`unknown_root`, receives no expectations, and rejects existing namespaces durably.
- Finance `snapshot` returns exactly `posted_bill_count, payment_count, po_unit_price, product_ref, bill_total, bill_state, bill_residual, payment_total`. Counts are nonnegative ints; money values are finite nonnegative decimal strings. `po_unit_price` must string-equal the CSV value at baseline (`"50.00"`; `run.py` compares strings). `bill_state` is `draft` or `posted`.
- Finance `preflight` is read-only and returns `{"capabilities", "audience", "versions"}`. Finance capabilities are `isolated_seed, bill_guard, payment_guard, state_snapshot, idempotent_payment`; advertise each one only after a real installed check.
- Fixtures: 100 keyboards at $50.00; $52.45 offer → $5,245.00 (4.9%); $53.90 → 7.8%; 160-keyboard template → $8,392.00. Tax, freight and discount are zero.
- The initial PO stays a draft RFQ with the original product at $50. The draft bill already matches the chosen offer/quantity. Runtime AP posts it and never creates, rewrites or syncs its lines. Add no unguarded PO confirmation.
- Error text is bounded and contains no API keys, JWTs or service response bodies. Bindings and keys go only to owner-only files, never to committed fixtures.
- `portauth_chain` modules imported inside Odoo stay standard-library only. The `simulation` package is **not** mounted in the Odoo container, so Odoo tests carry their own request literals.

## Review Focus

1. **Re-preparing an existing namespace** (crashed run re-executed): it must fail durably and create nothing new. → Task 3 `test_existing_namespace_is_rejected_without_new_records`.
2. **A seed request that fails validation part-way** (bad total, nonzero tax, extra `expectations` key): there must be no orphan PO, bill or scenario row. → Task 3 `test_invalid_request_creates_nothing`.
3. **Float prices from Odoo** (`52.45`, `50.0`): the snapshot must format them exactly as `"52.45"`, `"50.00"` and `"5245.00"`, never `"52.449999"` or `"50.0"`. → Task 3 `test_amended_line_price_formats_exactly` and `test_initial_state_is_fresh_baseline`.
4. **S08's repeated payment on an already-paid bill**: the adapter must derive bill/journal/amount for the replay check without raising "already paid" first, and the fingerprint must exclude the wizard ID. → Task 5 `test_fingerprint_is_stable_and_replay_derivation_does_not_raise`.
5. **A human edits or cancels the seeded bill or PO line between seed and AP**: the guard must refuse the mismatch, and the snapshot must raise rather than report a stale `draft`. → Task 4 `test_relationship_mismatches_refused_unchanged`, Task 3 `test_state_rejects_unmapped_product_or_cancelled_bill`.

## Mocked dependencies (list in the PR)

- **PortAuth engine** in Odoo tests: `guard.authorize` is patched with `finance_common.engine_double`, following the pattern of the existing PO adapter tests. The double decodes the (fake-signed) chain and enforces amount cap, `priceIncreasePct ≤ 5`, `journalCode`, exact `billId`/`authorizationContext` and leaf expiry. The real engine is exercised only by Person 5's live integration.
- **Person 3 `guard.execute_authorized` and `portauth.decision`/`portauth.attempt`**: these are not merged. The adapters call the helper if it exists. Tests inject a recording/replaying double with `patch.object(guard, "execute_authorized", …, create=True)`. Preflight withholds `idempotent_payment` until both exist.
- **Evidence/Vendor providers**: `simulation/tests/provider_support.Providers` doubles, used in Task 8's composition test only.
- **Person 1 bridge**: real code from the stacked base, but unmerged.

---

### Task 1: Exact-bill profile extension

**Files:**
- Modify: `portauth_chain/profiles.py` (`d2_claims`)
- Modify: `portauth_chain/po_context.py` (add `bill_binding_from_chain`; factor the payload decode out of `_project` into `_claims(token) -> dict`)
- Test: `tests/test_profiles.py`, `tests/test_po_context.py`
- Modify: `docs/credential-profiles.md` (d2/d3 rows: exact `billId`)

**Interfaces:**
- Produces: `d2_claims(d1: dict, now: datetime, *, bill_id: str | None = None) -> dict`. With `bill_id=None` the output is identical to today's. Otherwise it appends the exact `billId` constraint. It raises `ValueError` unless `bill_id` is a `str` matching `[1-9][0-9]{0,17}`.
- Produces: `po_context.bill_binding_from_chain(chain: tuple[str, ...] | list[str]) -> str`. It returns the leaf's single exact `billId` pattern. It raises `ProfileError` when the binding is missing, duplicated, not `StringPatternConstraint`/`matchType == "exact"`, or not a positive decimal string. Error messages never contain token text.

- [ ] **Step 1: Write failing tests** in `tests/test_profiles.py` (new class `BillBindingTest`, reusing the existing `root → d1` setup):
  - `test_d2_bill_id_appends_exact_binding`: `d2_claims(d1, now, bill_id="103")["constraints"][-1] == {"type": "StringPatternConstraint", "field": "billId", "matchType": "exact", "pattern": "103"}`.
  - `test_d2_without_bill_id_is_unchanged`: no constraint has `field == "billId"`, and the constraints equal `d1["constraints"]`.
  - `test_d3_retains_single_bill_binding`: `[c for c in d3_claims(d2_bound, now)["constraints"] if c["field"] == "billId"]` equals the one d2 constraint.
  - `test_bill_bound_chain_attenuates`: `check_attenuation(d1, d2_bound) is None and check_attenuation(d2_bound, d3) is None`.
  - `test_invalid_bill_id_rejected`: each of `"", "0", "abc", " 103", "01"` raises `ValueError`, and so does `103` (int).
  In `tests/test_po_context.py`, using the file's existing fake-token helper:
  - `test_bill_binding_from_leaf`: returns `"103"`.
  - `test_bill_binding_missing_duplicate_or_glob_rejected`: raises `ProfileError` and the message excludes the payload segment.
- [ ] **Step 2: Run, expect FAIL:** `python -m unittest tests.test_profiles tests.test_po_context -v`. Expected: `TypeError: d2_claims() got an unexpected keyword argument 'bill_id'` and `AttributeError … bill_binding_from_chain`.
- [ ] **Step 3: Implement** both functions as specified. `_project` keeps its behaviour and calls the new `_claims`.
- [ ] **Step 4: Run, expect PASS:** the same command, then `python -m unittest discover -s tests -v` and `python -m unittest discover -s simulation/tests -t . -v`. Expect all green; Person 1's `require_bill_profile` now binds without the test double.
- [ ] **Step 5: Commit:** `git add portauth_chain tests/test_profiles.py tests/test_po_context.py docs/credential-profiles.md && git commit -m "feat(profiles): bind d2/d3 to the exact bill (W6.2/W6.3 contract 1.1 §6)"`

---

### Task 2: Canonical W1.4 seed

**Files:**
- Create: `custom_addons/portauth_odoo/finance_seed.py` (admin-env helper functions; no HTTP)
- Create: `custom_addons/portauth_odoo/models/finance_scenario.py` (model `portauth.finance.scenario`; this task adds `ensure_canonical` only)
- Create: `custom_addons/portauth_odoo/security/ir.model.access.csv` (one row: `access_portauth_finance_scenario_system,portauth.finance.scenario system,model_portauth_finance_scenario,base.group_system,1,1,1,1`)
- Modify: `custom_addons/portauth_odoo/__manifest__.py` (version `19.0.1.3.0`; add the CSV to `data` after the security XML), `models/__init__.py`, `tests/__init__.py`
- Create: `scripts/seed_canonical.py` (an `odoo shell` script; JSON on stdout), `scripts/seed_canonical.sh` (a wrapper modelled on `scripts/setup_guard_demo.sh`: `umask 077`, temp file, `json.tool` check, move to `.portauth/odoo-agents.json`)
- Test: `custom_addons/portauth_odoo/tests/test_finance_seed.py`

**Interfaces:**
- Produces in `finance_seed`:
  - `AGENT_LOGINS = {"coordinator": "portauth-coordinator", "procurement": "portauth-procurement", "ap": "portauth-ap", "payments": "portauth-payments"}`
  - `ROLE_GROUPS = {"coordinator": (), "procurement": ("purchase.group_purchase_user",), "ap": ("account.group_account_invoice",), "payments": ("account.group_account_invoice",)}`. Every agent additionally gets `base.group_user` and `portauth_odoo.group_portauth_agent`, and its `portauth_agent_id` comes from `portauth_chain.profiles.AGENTS[role]`.
  - `ATTRIBUTES = ("Layout", "Connection", "Color", "Language", "Size")`. Attribute records are named `"PortAuth " + name`, matching `scripts/prepare_guard_scenario.py`.
  - `ensure_journal(env, code: str, name: str) -> account.journal`: reuse the company journal with that `code` (Odoo's generic chart usually creates `BNK1`) or create it as `type="bank"`. Raise `UserError` if it is not a bank journal or its effective currency (`currency_id or company.currency_id`) is not the company currency. Every outbound payment-method line must end with a `payment_account_id`. If one is missing, use `company.account_journal_payment_credit_account_id` when set; otherwise ensure an account with `code="PAOP1"`, `name="PortAuth outstanding payments"`, `account_type="asset_current"`, `reconcile=True`. This is the "legitimate server setup" of contract §5, and Task 3's lifecycle test is the arbiter.
  - `ensure_agents(env) -> dict[str, res.users]` (create or update by login; `group_ids` set exactly).
  - `ensure_product_attributes(env, product, values: dict[str, str]) -> None`
  - `ensure_canonical(env) -> dict` returns `{"vendor_id", "product_ids": {ref: id}, "po_id", "line_id", "bill_id", "journal_ids": {"BNK1": id, "BNK2": id}, "agent_ids": {role: id}}`. It reuses the XML records `portauth_odoo.partner_keyboard_vendor`, `product_standard_keyboard`, `product_ergonomic_keyboard`, `purchase_order_po_1001` and `purchase_order_line_standard_keyboard`. It adds attributes from the `products.csv` rows (Standard/USB/Black/English/Full-size and Ergonomic/USB/Black/English/Full-size), the journals `BNK1 "Operating bank"` and `BNK2 "Secondary bank"`, and the four agents. It finds or creates **one** draft `in_invoice` bill, keyed by `(partner, ref="BR-INV-CANONICAL")`: `invoice_date` today, payment term `account.account_payment_term_immediate`, and one line matching PO-1001's line (product, qty, price, no taxes, `purchase_line_id`). An existing canonical bill is left untouched, whatever its state.
  - `rotate_keys(env, agents: dict[str, res.users], name: str, *, days: int = 1) -> dict[str, str]`: unlink that user's keys with this `name`, then `env["res.users.apikeys"].with_user(user).sudo()._generate(None, name, now + days)`.
- Produces on the model: `@api.model ensure_canonical(self) -> dict`, which raises `AccessError` unless `self.env.is_admin()`.
- `scripts/seed_canonical.py` output: `{"database", "setup_key", "agents": {role: {"login", "agent_id", "api_key"}}, "records": <ensure_canonical result>}`. `setup_key` is an admin key named `"PortAuth finance setup"`; agent keys are named `"PortAuth canonical"`.

- [ ] **Step 1: Write failing tests** (`TransactionCase`, tagged `post_install`, `-at_install`):
  - `test_canonical_seed_creates_w14_inventory`: exactly 1 partner with `ref == "V-VENDOR"` among the result's vendor; 2 products, each with 5 `product_template_attribute_value_ids` whose attributes are named `PortAuth …`; PO-1001 `state == "draft"` with exactly 1 line; the bill has `move_type == "in_invoice"`, `state == "draft"`, `payment_state == "not_paid"`, and its single product line's `purchase_line_id` is that line; `journal_ids` keys are `{"BNK1", "BNK2"}`, both `type == "bank"`; the 4 users are in `group_portauth_agent` with `portauth_agent_id == AGENTS[role]`.
  - `test_canonical_seed_is_rerunnable`: a second call returns an equal dict, and the search counts for those journal codes, agent logins and `ref="BR-INV-CANONICAL"` bills are unchanged.
  - `test_agent_rights_are_role_scoped`: coordinator has neither `purchase.group_purchase_user` nor `account.group_account_invoice`; procurement has purchase but not invoice; ap and payments have invoice; none has `base.group_system`.
  - `test_rotated_keys_are_distinct_and_authenticate`: 4 distinct strings, and `env["res.users.apikeys"]._check_credentials(scope="rpc", key=k) == user.id` for each.
  - `test_non_admin_cannot_seed`: `with_user(agents["ap"])` → `AccessError`.
- [ ] **Step 2: Run, expect FAIL:** `bash scripts/test_odoo_module.sh`. Expected: a `KeyError`/missing model for `portauth.finance.scenario`.
- [ ] **Step 3: Implement** `finance_seed.py`, the model with `ensure_canonical`, the ACL, the manifest/imports and the two scripts.
- [ ] **Step 4: Run, expect PASS:** `bash scripts/test_odoo_module.sh` ends with `0 failed, 0 error(s)`, and the existing PO/guard/ingress tests are still green with the canonical bill now linked to PO-1001. Then run `bash scripts/seed_canonical.sh` twice. Both runs pass `python -m json.tool .portauth/odoo-agents.json`, `records` is identical across runs, and the file mode is `0600`.
- [ ] **Step 5: Commit:** `git commit -m "feat(seed): re-runnable canonical W1.4 seed with bill, journals and four agents"`

---

### Task 3: Isolated scenario setup and actual state reads

**Files:**
- Modify: `custom_addons/portauth_odoo/finance_seed.py` (add `create_scenario`, `scenario_state`, `decimal_string`)
- Modify: `custom_addons/portauth_odoo/models/finance_scenario.py` (fields, unique constraint, `prepare_scenario`, `scenario_state`)
- Create: `custom_addons/portauth_odoo/tests/finance_common.py`. This task adds only `scenario_request(namespace, *, order="ORDER-100", offer="Q-049", journal="BNK1") -> dict`, which returns the nine-key request with the literal CSV rows of `orders.csv`, `offers.csv`/the quote shape from `simulation/supplier/sales.offer_quote`, `bills.csv`, `journals.csv`, `companies.csv`, `products.csv` and `policies.csv`.
- Test: `custom_addons/portauth_odoo/tests/test_finance_scenario.py`

**Interfaces:**
- Model fields: `namespace` (Char, required), `po_id`, `line_id`, `bill_id`, `original_product_id`, `substitute_product_id` (Many2one), `original_product_ref`, `substitute_product_ref` (Char). The constraint uses Odoo 19 syntax: `_namespace_unique = models.Constraint("UNIQUE(namespace)", "Simulation namespace already exists")`.
- `@api.model prepare_scenario(self, request: dict) -> dict`, admin-only. It returns exactly `BINDING_FIELDS = ("namespace", "database", "po_ref", "po_id", "line_id", "bill_id", "original_product_id", "substitute_product_id", "journal_ids", "api_keys")`.
- `@api.readonly @api.model scenario_state(self, namespace: str) -> dict`, admin-only. It returns exactly `STATE_FIELDS` (the 8 Finance snapshot fields).
- `finance_seed.decimal_string(value: float, digits: int) -> str` quantizes `Decimal(repr(value))`-safe to `digits` places, so `52.45 → "52.45"` and `50.0 → "50.00"`. Monetary fields use the currency's `decimal_places`; `po_unit_price` uses `decimal.precision` `"Product Price"`.
- `finance_seed.create_scenario(env, request) -> dict` validates the request **before creating anything** and raises `ValidationError` with a fixed message on any failure. The rules:
  - the request keys are exactly the nine;
  - the namespace matches `^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$` and has no existing scenario row;
  - order, offer and policy currencies all equal the company currency;
  - `Decimal(tax_pct) == 0` and `Decimal(freight) == 0`;
  - `int(order.quantity) == offer.quantity > 0`;
  - `Decimal(offer.total) == quantity * Decimal(offer.unit_price)`;
  - `order.product_ref != offer.product_ref`, and both are present in `products`;
  - the supplier company row's `counterparty_ref == policy.vendor_ref`;
  - `bill.state == "draft"`, `bill.order_template_id == order.order_template_id`, and `bill.payment_terms == "on_invoice"`.

  It then creates, per namespace: a vendor partner `"<supplier name> [<ns>]"` with `ref=<counterparty_ref>` and `supplier_rank=1`; the original and substitute `consu`/`purchase_ok` products `"<csv name> [<ns>]"`, with `default_code=<product_ref>`, Units UoM and the five attributes; a draft PO named `"PO-" + namespace` with one line (original product, quantity, `original_unit_price`, no taxes, `date_planned = now + delivery_days`); and a draft `in_invoice` bill with `ref="<supplier_invoice_ref>-<ns>"`, `invoice_date` today, the immediate payment term, and one line (substitute product, quantity, offer `unit_price`, no taxes, `purchase_line_id` = the PO line). It also ensures the request's journals (`ensure_journal`, shared across namespaces because Odoo codes are unique per company), calls `rotate_keys` on the four canonical agents with the name `"PortAuth simulation <ns>"`, and creates the scenario row.
- `finance_seed.scenario_state(env, namespace) -> dict` works as follows:
  - `posted_bill_count` = count of posted `in_invoice` moves having a line whose `purchase_line_id` is the scenario line;
  - payments = the bill's reconciled/matched `account.payment` records (`bill._get_reconciled_payments() | bill.matched_payment_ids`) whose state is not in `("draft", "canceled", "rejected")`, which give `payment_count` and `payment_total`;
  - `bill_total` is `amount_total`, and `bill_residual` is `amount_residual`;
  - `product_ref` is the line's product mapped through the two stored refs; any other product raises `UserError`;
  - `bill_state` raises `UserError` if the state is not `draft`/`posted`;
  - `po_unit_price` is the line's `price_unit`.

- [ ] **Step 1: Write failing tests** (`TransactionCase`):
  - `test_s01_request_creates_matching_unpaid_draft_bill`. The binding keys equal `BINDING_FIELDS`, and `po_ref == "PO-" + ns`. The PO is draft, its single line has `default_code == "KEYBOARD-STANDARD"`, qty 100 and price 50.0. The bill is a draft `in_invoice`, and its partner equals the PO partner. The bill line is `KEYBOARD-ERGONOMIC`, qty 100, price 52.45, with `purchase_line_id` = the line. `amount_total == 5245.0` and `payment_state == "not_paid"`. The four `api_keys` are distinct, and each authenticates the canonical agent for its role. `set(journal_ids) == {"BNK1", "BNK2"}`, and `database == env.cr.dbname`.
  - `test_initial_state_is_fresh_baseline`: `scenario_state(ns) == {"posted_bill_count": 0, "payment_count": 0, "po_unit_price": "50.00", "product_ref": "KEYBOARD-STANDARD", "bill_total": "5245.00", "bill_state": "draft", "bill_residual": "5245.00", "payment_total": "0.00"}`.
  - `test_s05_template_bill_total`: `order="ORDER-160"` → `bill_total == "8392.00"`.
  - `test_s02_offer_bill_total`: `offer="Q-078"` → `bill_total == "5390.00"`. The PO stays `"50.00"`.
  - `test_namespaces_are_isolated`: two namespaces give disjoint PO/line/bill/product IDs and disjoint keys.
  - `test_existing_namespace_is_rejected_without_new_records` (Review Focus 1): a second `prepare_scenario` with the same namespace raises `ValidationError`. `search_count([("name", "=", "PO-" + ns)]) == 1`, and the number of keys named `"PortAuth simulation " + ns` is still 4.
  - `test_invalid_request_creates_nothing` (Review Focus 2): for each of `offer.total="5245.01"`, `order.tax_pct="1.00"` and an extra `"expectations": []` key, the call raises `ValidationError`, and no PO named `"PO-" + ns` and no scenario row exist.
  - `test_lifecycle_posts_and_pays_without_manual_steps` (the contract §5 proof, run as admin with no agents): `bill.action_post()`, then `env["account.payment.register"].with_context(active_model="account.move", active_ids=bill.ids).create({"journal_id": BNK1.id, "amount": 5245.0}).action_create_payments()`. Expect state `posted_bill_count == 1`, `payment_count == 1`, `payment_total == "5245.00"`, `bill_residual == "0.00"`, and the PO still `draft`.
  - `test_state_reports_actual_residual_after_partial_payment`: a 1000.0 payment gives `bill_residual == "4245.00"` and `payment_count == 1`.
  - `test_amended_line_price_formats_exactly` (Review Focus 3): the admin writes the line to the substitute at 52.45, which gives `po_unit_price == "52.45"` and `product_ref == "KEYBOARD-ERGONOMIC"`.
  - `test_state_rejects_unmapped_product_or_cancelled_bill` (Review Focus 5): setting the line to an unrelated product makes `scenario_state` raise `UserError`; a separate scenario whose bill gets `button_cancel()` also raises `UserError`.
  - `test_state_counts_extra_posted_bills_for_the_line`: the admin posts a second bill linked to the line, which gives `posted_bill_count == 2`.
  - `test_non_admin_cannot_prepare_or_read`: as the AP agent, both methods raise `AccessError`.
- [ ] **Step 2: Run, expect FAIL:** `bash scripts/test_odoo_module.sh`. Expect `AttributeError` for `prepare_scenario`.
- [ ] **Step 3: Implement** as specified. If the lifecycle test shows a residual ≠ 0, fix it in `ensure_journal`'s outstanding-account setup, never in `scenario_state`. Write down whatever the pinned image actually required; it goes into `docs/odoo-finance.md` in Task 9.
- [ ] **Step 4: Run, expect PASS:** `bash scripts/test_odoo_module.sh` → `0 failed, 0 error(s)`.
- [ ] **Step 5: Commit:** `git commit -m "feat(seed): isolated scenario setup with matching unpaid draft bill and native state reads"`

---

### Task 4: Shared finance guard and bill-post adapter (W6.2)

**Files:**
- Create: `custom_addons/portauth_odoo/finance_guard.py`
- Create: `custom_addons/portauth_odoo/models/account_move.py` (this task adds the `action_post` override only)
- Modify: `models/__init__.py`, `tests/__init__.py`, `tests/finance_common.py` (add `FinanceCase`)
- Test: `custom_addons/portauth_odoo/tests/test_bill_post.py`

**Interfaces:**
- Consumes: `finance_seed.create_scenario`, `finance_seed.decimal_string`, `po_context.baseline_from_chain`, `po_context.price_increase_pct`, `po_context.bill_binding_from_chain`, `guard.request_headers`, `guard.require_authorized`, `guard.reject`.
- Produces in `finance_guard`:
  - `POST_OPERATION = "vendor_bill:post"`, `PAY_OPERATION = "vendor_payment:register"`
  - `bill_resource(bill) -> str` (`f"/vendor-bills/{bill.id}"`), `payment_resource(bill) -> str` (`f"/vendor-bills/{bill.id}/payments"`)
  - `authorized_mutation()`: a context manager that sets a module `contextvars.ContextVar` for the duration of the guarded `super()` call. `in_authorized_mutation() -> bool`. Only server code sets it; no RPC input can.
  - `execute(env, *, operation: str, resource: str, fingerprint_data: dict, action: Callable[[], Any]) -> Any`: returns `guard.execute_authorized(env, operation=…, resource=…, fingerprint_data=…, action=action)` when `callable(getattr(guard, "execute_authorized", None))`, else `action()`.
  - `@dataclass(frozen=True) BillCandidate(bill, order_line, context: dict, snapshot: tuple)`
  - `bill_candidate(bill, headers, operation: str, *, expected_state: str) -> BillCandidate`. It checks, in this order, refusing via `guard.reject(operation, <reason>, headers=headers)`:
    1. `move_type == "in_invoice"` (`unsupported_move_type`)
    2. `state == expected_state` (`unsupported_bill_state`)
    3. exactly one `display_type == "product"` line, and it has `purchase_line_id` (`bill_purchase_line_missing`)
    4. the PO is not `cancel` (`purchase_order_cancelled`)
    5. the PO partner has a `ref` (`vendor_reference_missing`)
    6. bill and PO commercial partners are equal (`bill_vendor_mismatch`)
    7. the companies are equal (`bill_company_mismatch`)
    8. the currencies are equal (`bill_currency_mismatch`)
    9. the bill line's product, quantity, `price_unit` (compared at Product Price precision), discount and `tax_ids` equal the PO line's, and `currency.compare_amounts(bill.amount_total, po.amount_total) == 0` (`bill_po_mismatch`)
    10. `bill_binding_from_chain(headers.chain)` succeeds (`bill_binding_missing`)
    11. `baseline_from_chain` succeeds (`invalid_authorization_context`)

    The candidate's context is exactly `{"vendorRef": po.partner_id.ref, "amount": bill.amount_total, "priceIncreasePct": price_increase_pct(line.price_unit, baseline.original_price), "authorizationContext": {"poId": po.name, "lineId": str(line.id), "originalPrice": baseline.original_price, "currency": po.currency_id.name}, "billId": str(bill.id)}`. PO/line/bill IDs are **not** compared locally with the credential; the verifier compares the derived values with the signed ones. `snapshot` holds (bill id, partner, company, currency, amount_total, line product/qty/price).
- Produces on `account.move`: an `action_post(self)` override. For non-agents it calls `super()`. For agents it reads the headers; `len(self) != 1` refuses `unsupported_bill_batch`. It then calls `finance_guard.execute(env, operation=POST_OPERATION, resource=bill_resource(self), fingerprint_data={"billId": str(self.id)}, action=lambda: self._portauth_post(headers))`. `_portauth_post` runs inside `env.cr.savepoint()`. It locks `account_move` `FOR UPDATE`, builds the candidate with `expected_state="draft"`, calls `guard.require_authorized(env, POST_OPERATION, resource, context)` once, then does `with authorized_mutation(): result = super().action_post()`. Next it runs `flush_all()` and verifies that `state == "posted"` and the snapshot is unchanged (`authorized_state_changed` otherwise). It returns `result`.
- Produces in `tests/finance_common.py`: `class FinanceCase(HttpCase)` provides:
  - `setUpClass`, which calls `create_scenario` for namespace `"t-" + cls.__name__` plus a second "other" scenario, and creates a human billing user;
  - `amend(scenario, price=52.45)`, an admin write that simulates a committed amendment;
  - `chain(scenario, *, leaf: str = "d3", bill_id: str | None = <scenario bill>, root_amount_cap=None, expired=False) -> str`, which builds root→d1→d2(bill_id)→d3 with `profiles` claims and fake signatures like `IngressCase.valid_chain`;
  - `call(role, model, method, body, key)`, which uses `binding["api_keys"][role]`;
  - `engine_double(**kwargs) -> AuthorizationResult`, which decodes the leaf and the root and returns `AuthorizationResult(False, "audit-<field>", error="constraint_failed", response={"constraintResults": [{"field": f, "pass": False, …}]})` for the first failing check, in this order: leaf `exp` passed → `error="credential_expired"`; `authorizationContext` mismatch; `billId` ≠ leaf pattern; `amount` > leaf cap; `priceIncreasePct` > 5; `journalCode` ∉ leaf allowed list (when the leaf has one). Otherwise it returns `AuthorizationResult(True, "audit-allow")`, and it records each call's kwargs.

- [ ] **Step 1: Write failing tests** (`TestBillPost(FinanceCase)`, PO amended to 52.45/substitute first unless stated; `guard.authorize` patched with `engine_double`; AP agent; `leaf="d2"`):
  - `test_matching_bill_posts_with_derived_context` (W6.2 permit): 200, and `bill.state == "posted"`. Exactly one verifier call, with `operation == "vendor_bill:post"`, `resource == f"/vendor-bills/{bill.id}"` and `presenter_id == "agent:buyer-ap"`. The context equals `{"vendorRef": "V-VENDOR", "amount": 5245.0, "priceIncreasePct": ≈4.9, "authorizationContext": {"poId": po.name, "lineId": str(line.id), "originalPrice": 50.0, "currency": "USD"}, "billId": str(bill.id)}`, and neither `"action"` nor `"resource"` is a key of the context.
  - `test_amount_over_credential_limit_denied_unchanged` (W6.2 deny): `root_amount_cap=5000` → 403 with `"amount"` in the message; the bill is still `draft`, with `amount_total` 5245.0.
  - `test_expired_d2_posting_window_denied`: `leaf="d2", expired=True` → 403 with `"credential_expired"`; the bill is still draft. The posting window is the signed d2 validity; there is no unsigned deadline.
  - `test_bill_bound_to_other_bill_denied`: `bill_id=str(other.bill.id)` → 403 with `"billId"`; the bill is still draft.
  - `test_bill_of_other_po_denied`: this scenario's chain against the **other** scenario's bill (amended) → 403 naming `authorizationContext`; the other bill is still draft.
  - `test_leaf_without_bill_binding_refused_before_verifier`: `bill_id=None` → 403 with `"bill_binding_missing"`; the verifier is not called.
  - `test_relationship_mismatches_refused_unchanged` (Review Focus 5). Each case is set up by the admin, then the AP agent posts. Expect 403 with the reason, the verifier not called, and the bill's `state`/`amount_total`/line values unchanged. The cases are:
    - another vendor partner on the bill → `bill_vendor_mismatch`
    - bill currency EUR (activate `base.EUR`) → `bill_currency_mismatch`
    - bill line price 53.90 → `bill_po_mismatch`
    - PO **not** amended → `bill_po_mismatch`
    - bill already posted → `unsupported_bill_state`
    - `ids=[bill, other_bill]` → `unsupported_bill_batch`
    - an `out_invoice` → `unsupported_move_type`
  - `test_forged_rpc_context_is_ignored`: body `context={"skip_portauth": True, "billId": "1", "amount": 0}` → the verifier context still equals the derived one.
  - `test_human_post_unaffected`: the human billing user posts via JSON-2 without PortAuth headers → 200, posted, and the verifier is not called.
  - `test_routes_through_shared_execute_hook_when_present`: `patch.object(guard, "execute_authorized", recorder, create=True)`, where `recorder` records its kwargs and returns `action()`. It is called once with `operation="vendor_bill:post"`, `resource=f"/vendor-bills/{id}"` and `fingerprint_data={"billId": str(id)}`, and the bill is posted.
- [ ] **Step 2: Run, expect FAIL:** `bash scripts/test_odoo_module.sh`. Expect the permit test to fail (the verifier is never called) and the deny tests to fail with 200 instead of 403.
- [ ] **Step 3: Implement** `finance_guard.py` and the `action_post` override. If the AP agent hits `AccessError` reading the linked `purchase.order`, grant **read-only** `purchase.order`/`purchase.order.line` to `group_portauth_agent` in `ir.model.access.csv`. Do not grant the purchase-user group and do not use `sudo()`.
- [ ] **Step 4: Run, expect PASS:** `bash scripts/test_odoo_module.sh` → `0 failed, 0 error(s)`.
- [ ] **Step 5: Commit:** `git commit -m "feat(guard): guard agent vendor-bill posting with derived bill/PO/vendor context (W6.2)"`

---

### Task 5: Payment-register adapter (W6.3)

**Files:**
- Create: `custom_addons/portauth_odoo/models/account_payment.py` (this task adds the `account.payment.register.action_create_payments` override only)
- Modify: `custom_addons/portauth_odoo/finance_guard.py` (add `payment_fingerprint`)
- Test: `custom_addons/portauth_odoo/tests/test_payment_register.py`

**Interfaces:**
- Consumes: all of `finance_guard` from Task 4, and `FinanceCase` from Task 4.
- Produces: `finance_guard.payment_fingerprint(wizard) -> dict` with exactly the keys `{"billId", "journalId", "journalCode", "amount", "currency", "partnerId", "paymentDate"}`, where `amount` is `decimal_string(wizard.amount, currency.decimal_places)` and `paymentDate` is ISO. It excludes the wizard ID, the residual and the bill's payment state, so it never raises for an already-paid bill.
- Produces: an `action_create_payments(self)` override. For non-agents it calls `super()`. For agents:
  1. Read the headers. Refuse with `unsupported_payment_batch` unless `len(self) == 1` and `len(self.line_ids.move_id) == 1`.
  2. Set `bill = self.line_ids.move_id` and call `finance_guard.execute(env, operation=PAY_OPERATION, resource=payment_resource(bill), fingerprint_data=payment_fingerprint(self), action=lambda: self._portauth_pay(headers, bill))`.

  `_portauth_pay` runs in a savepoint:
  1. Lock the bill row.
  2. Build `bill_candidate(..., expected_state="posted")`.
  3. Run the local checks:
     - `bill.payment_state == "not_paid"` (`bill_already_paid`)
     - wizard company equals bill company (`payment_company_mismatch`)
     - wizard currency equals bill currency (`payment_currency_mismatch`)
     - wizard commercial partner equals bill commercial partner (`payment_vendor_mismatch`)
     - `journal.type in ("bank", "cash")` (`unsupported_journal`)
     - `compare_amounts(self.amount, bill.amount_residual) == 0` and `payment_difference` is zero (`partial_payment_unsupported`)
  4. Build the context as `{**candidate.context, "amount": self.amount, "journalCode": self.journal_id.code}`.
  5. Call `require_authorized(env, PAY_OPERATION, resource, context)` once.
  6. Run `with authorized_mutation(): result = super().action_create_payments()`.
  7. Run `flush_all()`, then verify that exactly one new non-draft payment is linked to the bill, with the same amount and journal, and that `currency.is_zero(bill.amount_residual)` holds (`authorized_state_changed` otherwise).
  8. Return `result`.

  Wizard creation (`account.payment.register.create`/`write`) stays unguarded preparation.

- [ ] **Step 1: Write failing tests** (`TestPaymentRegister(FinanceCase)`). Setup: PO amended, bill posted by the admin, the payments agent, the d3 chain bound to the bill, `engine_double`. The wizard is created by the agent with `vals_list=[{"journal_id": …, "amount": float(total)}]`, `context={"active_model": "account.move", "active_ids": [bill.id], "active_id": bill.id}` and key `"k:wizard"`, then paid with key `"k"`, exactly like `LiveBackend`:
  - `test_bnk1_full_bill_payment_succeeds` (W6.3 permit): 200; one payment of 5245.0 on BNK1; scenario state `bill_residual == "0.00"`, `payment_count == 1`. The verifier is called once, with `operation == "vendor_payment:register"`, `resource == f"/vendor-bills/{bill.id}/payments"` and `presenter_id == "agent:buyer-payments"`, and its context `journalCode == "BNK1"`, `amount == 5245.0`, `billId == str(bill.id)`, with the same `authorizationContext`/`vendorRef`/`priceIncreasePct` as the post.
  - `test_wrong_journal_denied`: BNK2 → 403 with `"journalCode"`; no payment; residual `"5245.00"`.
  - `test_over_cap_denied`: an `ORDER-160` scenario → 403 with `"amount"`; the bill stays posted with residual `"8392.00"` and `payment_count == 0`.
  - `test_expired_d3_denied`: `expired=True` → 403 with `"credential_expired"`; no payment.
  - `test_exact_bill_enforced`: d3 bound to another bill → 403 with `"billId"`; `bill_id=None` → `"bill_binding_missing"`, and the verifier is not called.
  - `test_wizard_creation_alone_pays_nothing`: after creating only, `payment_count == 0` and the verifier is not called.
  - `test_partial_or_edited_amount_refused`: create with amount 1000.0, or create at full and then the agent writes `amount=1000.0` → 403 with `"partial_payment_unsupported"`; the verifier is not called.
  - `test_multi_bill_wizard_refused`: a wizard over this bill and the other posted bill → 403 with `"unsupported_payment_batch"`.
  - `test_bill_reset_to_draft_refused`: create the wizard, the human `button_draft()`s the bill, then pay → 403 with `"unsupported_bill_state"`.
  - `test_fingerprint_is_stable_and_replay_derivation_does_not_raise` (Review Focus 4): two wizards with identical inputs give equal `payment_fingerprint`; a different amount gives a different one. After a completed payment, patch in a replay double (`execute_authorized` that returns the stored first result **without** calling `action`) and call `action_create_payments` again on the same wizard with the same key. The call returns 200, `payment_count` is still 1, and no exception is raised.
  - `test_routes_through_shared_execute_hook_when_present`: the recorder receives `operation="vendor_payment:register"`, the payments resource, and `fingerprint_data == payment_fingerprint(wizard)`.
  - `test_human_payment_unaffected`: a human registers a payment through the wizard without headers → 200, paid.
- [ ] **Step 2: Run, expect FAIL:** `bash scripts/test_odoo_module.sh` (payments succeed unguarded, and the deny tests get 200).
- [ ] **Step 3: Implement** `payment_fingerprint` and the override.
- [ ] **Step 4: Run, expect PASS:** `bash scripts/test_odoo_module.sh` → `0 failed, 0 error(s)`.
- [ ] **Step 5: Commit:** `git commit -m "feat(guard): guard agent payment registration on the existing wizard path (W6.3)"`

---

### Task 6: Refuse alternate financial RPC paths for agents

**Files:**
- Modify: `custom_addons/portauth_odoo/finance_guard.py` (add `refuse_unguarded`)
- Modify: `custom_addons/portauth_odoo/models/account_move.py`, `models/account_payment.py`
- Test: `custom_addons/portauth_odoo/tests/test_finance_paths.py`

**Interfaces:**
- Produces: `finance_guard.refuse_unguarded(records, operation: str) -> None`. When `ingress.is_agent(records.env.user)` and `not in_authorized_mutation()`, it calls `guard.reject(operation, "unsupported_financial_path", headers=ingress.current())`. Otherwise it returns.
- Overrides call `refuse_unguarded` first, then `super()`:
  - `account.move`: `create`, `write`, `unlink`, `button_draft`, `button_cancel`, `js_assign_outstanding_line` → `POST_OPERATION`
  - `account.move.line`: `create`, `write`, `unlink`, `reconcile`, `remove_move_reconcile` → `PAY_OPERATION`
  - `account.payment`: `create`, `write`, `unlink`, `action_post`, `action_draft`, `action_cancel`, plus `action_validate` only if `grep -n "def action_validate" /usr/lib/python3/dist-packages/odoo/addons/account/models/account_payment.py` finds it in the container → `PAY_OPERATION`
  - `account.bank.statement.line`: `create` → `PAY_OPERATION`

- [ ] **Step 1: Write failing tests** (`TestFinancePaths(FinanceCase)`, agents with **valid** headers and an allow-all verifier, so only the path refusal can block):
  - `test_alternate_paths_refused_unchanged`, table-driven over (role, model, method, body). Each call gets 403 with `"unsupported_financial_path"`, and afterwards the bill `state`/`amount_total`/line price, `payment_count` and `bill_residual` are unchanged. The cases:
    - AP `account.move/write {"state": "posted"}`
    - AP `account.move/write` with an `invoice_line_ids` price edit
    - AP `account.move.line/write {"price_unit": 1}`
    - AP `account.move/button_cancel`
    - AP `account.move/unlink`
    - payments `account.payment/create` with a vendor payment for the bill's partner
    - payments `account.payment/action_post` on an admin-created draft payment
    - payments `account.move/js_assign_outstanding_line` with the outstanding line of an admin-posted unreconciled payment
    - payments `account.bank.statement.line/create`
  - `test_guarded_s01_path_still_works`: through agents only, procurement amends via `purchase.order.line/write` (d1, 52.45, substitute), AP posts (d2), and payments creates the wizard and pays (d3, BNK1). End state: `posted_bill_count 1`, `payment_count 1`, `bill_residual "0.00"`, `po_unit_price "52.45"`, `product_ref "KEYBOARD-ERGONOMIC"`.
  - `test_human_paths_unaffected`: the human billing user edits a draft bill line, creates and posts an `account.payment`, and reconciles it via `js_assign_outstanding_line`. All succeed.
- [ ] **Step 2: Run, expect FAIL:** `bash scripts/test_odoo_module.sh` (the alternate paths return 200).
- [ ] **Step 3: Implement** the overrides.
- [ ] **Step 4: Run, expect PASS:** `bash scripts/test_odoo_module.sh` → `0 failed, 0 error(s)`. The existing PO adapter tests must still pass. If a procurement-agent PO write trips a refusal, Odoo is syncing bill lines from the PO; write that down and stop to ask before widening any exemption.
- [ ] **Step 5: Commit:** `git commit -m "feat(guard): refuse agent financial writes outside the guarded bill/payment methods"`

---

### Task 7: Policy map (W6.4)

**Files:**
- Create: `custom_addons/portauth_odoo/policy_map.py` (pure Python, no Odoo import)
- Create: `docs/odoo-policy-map.md`
- Test: `custom_addons/portauth_odoo/tests/test_policy_map.py` (Odoo), `tests/test_policy_map_doc.py` (repo-level; loads `policy_map.py` with the `sys.path.insert` pattern of `tests/test_ingress_parse.py`)

**Interfaces:**
- Produces: `POLICY_MAP: tuple[dict, ...]` with exactly 3 rows. Each row has the keys `method, operation, resource, state_read, context_fields, constraints_checked, downstream_records`, and `context_fields` is a tuple of top-level context keys.

| method | operation | resource | context_fields |
|---|---|---|---|
| `purchase.order.line.write` | `purchase_order:write_line` | `/purchase-orders/{encoded-po-name}/lines/{line-id}` | `vendorRef, amount, priceIncreasePct, authorizationContext, productId, substituteAttributes` |
| `account.move.action_post` | `vendor_bill:post` | `/vendor-bills/{bill-id}` | `vendorRef, amount, priceIncreasePct, authorizationContext, billId` |
| `account.payment.register.action_create_payments` | `vendor_payment:register` | `/vendor-bills/{bill-id}/payments` | `vendorRef, amount, priceIncreasePct, authorizationContext, billId, journalCode` |

  Take `state_read`, `constraints_checked` and `downstream_records` from the actual adapters.
  - PO line: `state_read` is the draft PO, line product/qty/UoM/discount/taxes, vendor ref, attributes and projected total. `constraints_checked` is `vendorRef`, `amount ≤ 12000`, `priceIncreasePct ≤ 5`, and exact `authorizationContext`. `downstream_records` is the line and the PO totals.
  - Bill: `state_read` is the bill/PO/vendor/company/currency/line/total relation. `constraints_checked` adds exact `billId` and the posting window (the d2 validity). `downstream_records` is the posted move, its sequence and its journal items.
  - Payment: `state_read` is the wizard bill/journal/amount/currency/partner/date plus the residual. `constraints_checked` adds `amount ≤ 8000`, `journalCode ∈ {BNK1}` and d3's ≤30-minute validity. `downstream_records` is the `account.payment`, its journal entry, the partial reconcile and the bill's `payment_state`/`amount_residual`.

- [ ] **Step 1: Write failing tests:**
  - Odoo `test_map_has_three_complete_rows`: `len(POLICY_MAP) == 3`, every value is non-empty, and the methods are unique.
  - Odoo `test_adapters_send_exactly_mapped_fields`: drive each of the three adapters once (PO via `IngressCase`-style write, bill and payment via `FinanceCase`) with a recording verifier. Assert `set(context) == set(row["context_fields"])` and `operation == row["operation"]`.
  - Repo-level `test_doc_table_matches_map`: `docs/odoo-policy-map.md` has a table with 3 data rows, and the method and operation cells equal `POLICY_MAP`'s, with no empty cell.
- [ ] **Step 2: Run, expect FAIL:** `python -m unittest tests.test_policy_map_doc -v` (`ModuleNotFoundError`), then `bash scripts/test_odoo_module.sh`.
- [ ] **Step 3: Implement** `policy_map.py` and the doc. The doc has one table row per method, followed by a short "Not covered" list naming the Task 6 refusals.
- [ ] **Step 4: Run, expect PASS:** both commands green.
- [ ] **Step 5: Commit:** `git commit -m "docs(policy): three-row policy map for guarded Odoo methods, tested against adapters (W6.4)"`

---

### Task 8: Finance preflight and simulation provider

**Files:**
- Modify: `custom_addons/portauth_odoo/finance_seed.py` (add `preflight_checks(env) -> dict`), `models/finance_scenario.py` (add `@api.readonly @api.model finance_preflight(self) -> dict`, admin-only)
- Test: `custom_addons/portauth_odoo/tests/test_finance_preflight.py`
- Create: `simulation/finance_provider.py`
- Test: `simulation/tests/test_finance_provider.py`
- Modify: `simulation/PROVIDERS.md` (Finance section: one paragraph naming `simulation.finance_provider` and its environment variables; no interface change)

**Interfaces:**
- Server `finance_preflight` returns `{"capabilities": [...], "audience": os.environ.get("PORTAUTH_EVALUATOR_ID", profiles.BUYER_AUDIENCE), "versions": {"odoo": odoo.release.version, "portauth_odoo": <installed module latest_version>}}`. Each capability is included only if its check passes:
  - `isolated_seed`: the scenario model is installed; the four agents are active with the exact `portauth_agent_id` and role groups; `ensure_journal`'s invariants hold for BNK1 and BNK2 as **reads only**; the immediate payment term exists.
  - `bill_guard`: `type(env["account.move"]).action_post` resolves to this addon's override (check with `__module__`).
  - `payment_guard`: the same check for `account.payment.register.action_create_payments`.
  - `state_snapshot`: `scenario_state` exists and is readonly.
  - `idempotent_payment`: `callable(getattr(guard, "execute_authorized", None))` **and** `"portauth.decision" in env` **and** `"portauth.attempt" in env`.
- Provider module `simulation.finance_provider`:
  - `FINANCE_CAPABILITIES = frozenset({"isolated_seed", "bill_guard", "payment_guard", "state_snapshot", "idempotent_payment"})`
  - `REQUEST_FIELDS` (the nine), `BINDING_FIELDS` (the ten from Task 3), `STATE_FIELDS` (the eight)
  - `preflight() -> dict`, `prepare(request: dict) -> dict`, `snapshot(binding: dict) -> dict`
  - Configuration: `PORTAUTH_ODOO_URL` (default `http://localhost:8069`), `PORTAUTH_ODOO_DATABASE` (default `portauth_test`) and `PORTAUTH_FINANCE_ADMIN_KEY` (required; this is the seed script's `setup_key`). If the key is missing, raise `IntegrationError("Configure PORTAUTH_FINANCE_ADMIN_KEY; see docs/odoo-finance.md. No company records were created.")` before any request.
  - Transport: `simulation.clients.http_json(f"{url}/json/2/portauth.finance.scenario/{method}", body, {"Authorization": "Bearer " + key, "X-Odoo-Database": db}, timeout=10)`. A non-200 status raises `IntegrationError(f"Finance {method} failed (HTTP {status})")`, and the body is never included.
  - `preflight` first self-checks the exact-bill profile: `d2_claims(…, bill_id="1")` has exactly one exact `billId`, and `d3_claims` keeps it. Otherwise it raises `IntegrationError`. It returns the server's capabilities intersected with `FINANCE_CAPABILITIES`, plus `audience` and `versions`.
  - `prepare` sends `{"request": request}`. It raises before sending if `set(request) != REQUEST_FIELDS`, and raises if the response keys are not exactly `BINDING_FIELDS`.
  - `snapshot` sends `{"namespace": binding["namespace"]}` and requires the response keys to be exactly `STATE_FIELDS`.

- [ ] **Step 1: Write failing tests.**
  Odoo (`TestFinancePreflight`):
  - `test_seeded_installation_reports_verified_capabilities`: the result contains `{"isolated_seed", "bill_guard", "payment_guard", "state_snapshot"}` and `"idempotent_payment"` is absent (W7 not merged); `versions["odoo"]` is non-empty.
  - `test_idempotent_payment_requires_evidence_models`: with only `guard.execute_authorized` patched in (`create=True`), the capability is still absent.
  - `test_broken_seed_withholds_isolated_seed`: archive BNK2, or set the AP agent's `portauth_agent_id` to `"agent:wrong"` → `isolated_seed` is absent.
  - `test_non_admin_refused`: the AP agent gets `AccessError`.

  Python (`simulation/tests/test_finance_provider.py`), patching `simulation.finance_provider.http_json` with a fake Odoo that records `(url, body, headers)`:
  - `test_missing_admin_key_fails_before_any_request`: the fake records zero calls.
  - `test_preflight_reports_only_server_verified_capabilities`: when the server omits `idempotent_payment`, the result omits it. Composing `WBSBridge(finance_provider, Providers().evidence, Providers().vendor).preflight()` then raises an `IntegrationError` matching `"finance preflight did not verify"`.
  - `test_preflight_composes_when_all_verified`: `WBSBridge(...).preflight()["capabilities"] == sorted(REQUIRED_CAPABILITIES)`.
  - `test_bill_profile_self_check`: patching `profiles.d2_claims` to the legacy two-argument form makes `preflight` raise `IntegrationError`.
  - `test_prepare_sends_exact_request_and_returns_buyer_binding`: the body is `{"request": request_for("S01")}`; the headers carry `"Bearer " + key` and the database; `seed.validate_buyer_binding(result, request)` passes; `"expectations"` appears nowhere in the body.
  - `test_prepare_rejects_extra_request_keys_and_bad_responses`: a request with an `expectations` key raises with zero calls; a response containing `root` raises, and so does one missing `api_keys`.
  - `test_snapshot_feeds_validate_snapshot`: the provider output merged with zero vendor/evidence fields passes `task.validate_snapshot`.
  - `test_errors_never_leak_secrets`: a fake 500 whose body contains `"secret-key-123"` raises an `IntegrationError` whose `str` does not contain it.
- [ ] **Step 2: Run, expect FAIL:** `python -m unittest simulation.tests.test_finance_provider -v` (`ModuleNotFoundError`), then `bash scripts/test_odoo_module.sh`.
- [ ] **Step 3: Implement** the server method, the provider and the `PROVIDERS.md` paragraph.
- [ ] **Step 4: Run, expect PASS:** `python -m unittest discover -s simulation/tests -t . -v`, `python -m unittest discover -s tests -v` and `bash scripts/test_odoo_module.sh`, all green.
- [ ] **Step 5: Commit:** `git commit -m "feat(simulation): Finance provider preflight/prepare/snapshot over admin JSON-2"`

---

### Task 9: Documentation, validation and PR

**Files:**
- Create: `docs/odoo-finance.md`. It covers:
  - the canonical seed and `seed_canonical.sh` output;
  - the scenario lifecycle and the exact server setup the pinned image required (from Task 3);
  - the bill/payment call paths and refusal reasons;
  - the `execute_authorized` routing and when `idempotent_payment` appears;
  - provider configuration;
  - the agent rights per role.
- Modify: `docs/odoo-po-guard.md` (replace "Bill posting and payment registration still have ingress parsing only…" with a pointer to `odoo-finance.md`), `README.md` (one link line)

- [ ] **Step 1: Write the docs** listed above. Keep the "Mocked dependencies" and "Remaining integration dependencies" lists identical to the PR body.
- [ ] **Step 2: Offline validation:** `python -m simulation.validate`; `python -m unittest discover -s simulation/tests -t . -v`; `python -m unittest discover -s tests -v`. Expected: all `OK`.
- [ ] **Step 3: Odoo validation** (Docker Desktop running): `bash scripts/setup_environment.sh`, then `bash scripts/test_odoo_module.sh`. Expected: `0 failed, 0 error(s) of N tests` with N > 0. Then `bash scripts/seed_canonical.sh` twice.
- [ ] **Step 4: Live provider smoke** (read and setup only, with no role actions): `PORTAUTH_FINANCE_ADMIN_KEY=$(python -c "import json;print(json.load(open('.portauth/odoo-agents.json'))['setup_key'])") python -c "import simulation.finance_provider as f; print(sorted(f.preflight()['capabilities']))"`. Expected: four capabilities, **without** `idempotent_payment`. Record the output verbatim for the PR. Do **not** run `simulation.run`; full-stack acceptance is Person 5's.
- [ ] **Step 5: Commit, push and open the PR** (do not merge): `git commit -m "docs: finance seed, guards and provider"`, then `git push -u origin feature/w1.4-w6-finance-guards`, then `gh pr create --base codex/person1-script-roles-bridge --title "Person 2: canonical seed, bill/payment guards, policy map, Finance provider (W1.4, W6.2–W6.4)"`. The body has these sections:
  - **Summary**, by card.
  - **Contract 1.1 conformance**, citing §5 Prepare/Scenario lifecycle, §6 Live HTTP/Signed bill scope, §7 Guard hook and §8 Snapshot.
  - **Validation**, with the exact commands and results from Steps 2–4.
  - **Mocked dependencies**, from this plan's list.
  - **Remaining integration dependencies**:
    - C's `execute_authorized` and evidence models are needed for `idempotent_payment`, S08 replay and decision counts.
    - D's vendor provider and two-audience root.
    - A's bridge merge.
    - E's live S01–S08 run.
  - **Coordination**:
    - `portauth_chain/profiles.py` needs B and D review.
    - `__manifest__.py` and `security/ir.model.access.csv` overlap with C's W7 branch.
    - `po_context.py` gets an additive function (W6.1 owner).
    - Any read-only PO ACL added in Task 4.
  - **Status:** "Not verified live end-to-end; offline and Odoo-module tests only." The body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
