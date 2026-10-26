# WBS 2 — Credentials and Trust Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Define the buyer root and d1–d3 delegation credentials, generate and load the five signing keys, issue a live root through PortAuth, and build one valid four-credential chain plus ≥ 10 deny fixtures.

**Architecture:** A new dependency-light package `portauth_chain/` holds the profiles (pure functions that return JWT claim dicts), a Python mirror of PortAuth's attenuation rule, key handling, JWT signing, the chain header codec, and the fixture builder. The live root comes from PortAuth's issuer (which signs with the buyer key we install into its database); delegations are signed by agent keys locally. Tests use ephemeral keys and a test-only chain oracle that reproduces PortAuth's error codes, so CI needs no Docker and no secrets.

**Tech Stack:** Python 3.10+, `unittest` (existing convention), PyJWT[crypto] for ES256, `tzdata` for `zoneinfo` on Windows, `urllib` for HTTP (existing convention).

**Spec:** `docs/task-cards.md` (WBS 2, gitignored local copy) and `BASELINE.md` (W1.3 findings this plan argues from).

## Global Constraints

- PortAuth pinned at commit `53328ce3a28e958316da378c9d97dbccdb974234`.
- Root: operations, approved vendors, **$12,000** cap, **Friday** expiry, `authorizationContext` (PO ID, line ID, original price, currency); every constraint has a `type`.
- `authorizationContext` is carried as typed exact-match constraints (user decision, 2026-10-15) because PortAuth drops custom claims.
- Payments leaf: amount ≤ **$8,000**, journal list, **30-minute** window (W6.3 values the d3 profile must already grant).
- Price amendments: 4.9 % permitted, 7.8 % denied (W6.1) → cap `priceIncreasePct ≤ 5`.
- Keys: 1 buyer issuer key + 4 agent keys, ES256 (P-256), loaded from env vars; **0 private keys in the repo**.
- Chain header limit: **32 KiB** (W4.3).
- Permission strings must match PortAuth's `^[a-zA-Z0-9_]+:[a-zA-Z0-9_]+$`.
- No third-party deps beyond `requirements.txt`; existing `agents/` and its tests keep passing.

## Review Focus

1. Root issued on a Friday at or after 17:00 Chicago time → expiry is the *next* Friday, not a past instant; before 17:00 Friday → same day. (Task 2)
2. Payments leaf minted when the parent has < 30 min left → leaf `exp` equals parent `exp`, never later. (Task 3)
3. Key env var missing or not valid base64url JSON → error names the variable and never echoes the value. (Task 1)
4. `keys generate` run a second time → refuses to overwrite `.portauth/keys.env` without `--force` (losing the issuer key invalidates every root). (Task 1)
5. Engine returns `deny`, HTTP 422, or is unreachable during `issue_root` → exit status 1 with the reason printed; root file is still saved for diagnosis. (Task 4)

---

## File Structure

| File | Responsibility |
| --- | --- |
| `requirements.txt` | Pinned `PyJWT[crypto]`, `cryptography`, `tzdata` |
| `portauth_chain/__init__.py` | Package marker |
| `portauth_chain/keys.py` | Key names, env var names, generate/load/public JWK, issuer-key SQL, CLI |
| `portauth_chain/tokens.py` | `sign` / `decode_unverified` for ES256 JWTs |
| `portauth_chain/profiles.py` | Identities, constants, `AuthorizationContext`, root and d1–d3 claim builders, request-context builder |
| `portauth_chain/attenuation.py` | `check_attenuation(parent, child)` mirroring PortAuth `verifyAttenuation` plus an expiry check |
| `portauth_chain/issue_root.py` | Issue a root at the live issuer and verify it at the engine; CLI |
| `portauth_chain/header.py` | `X-PortAuth-Chain` codec and 32 KiB limit |
| `portauth_chain/fixtures.py` | `build_valid_chain`, `DENY_FIXTURES`, CLI writer |
| `docs/credential-profiles.md` | Root and d1–d3 profile tables; context fields per action |
| `docs/examples/root-credential.json` | Decoded root payload example |
| `tests/chain_oracle.py` | Test-only offline diagnoser returning PortAuth error codes |
| `tests/test_keys.py`, `test_profiles.py`, `test_attenuation.py`, `test_issue_root.py`, `test_fixtures.py` | One per task |

---

### Task 1: Keys and token signing (W2.3)

**Files:**
- Create: `requirements.txt`, `portauth_chain/__init__.py`, `portauth_chain/keys.py`, `portauth_chain/tokens.py`, `portauth_chain/profiles.py` (identity constants `BUYER_ISSUER_ID`, `BUYER_AUDIENCE`, `AGENTS` only — Task 2 extends it)
- Modify: `.gitignore` (add `.venv/`)
- Test: `tests/test_keys.py`

**Interfaces:**
- Produces:
  - `KEY_NAMES = ("buyer_issuer", "coordinator", "procurement", "ap", "payments")`
  - `env_var(name: str) -> str` → `"PORTAUTH_KEY_" + name.upper()`
  - `generate_private_jwk(kid: str) -> dict` (EC P-256 JWK with `d`, `kid`, `alg="ES256"`, `use="sig"`)
  - `encode_env_value(jwk: dict) -> str` / `load_private_jwk(name: str, environ: Mapping[str, str] = os.environ) -> dict` — env value is base64url(JSON), no padding
  - `public_jwk(private_jwk: dict) -> dict` (drops `d`)
  - `class KeyConfigError(RuntimeError)`
  - `kid_for(name: str) -> str` — issuer: `f"{BUYER_ISSUER_ID}/buyer-1"`; agents: `f"{AGENTS[name]}#key-1"`
  - `generate_key_files(out_dir: Path, force: bool = False) -> Path` writes `keys.env` (mode 600, `export VAR='value'` lines) and `jwks/<name>.json` public JWKS; raises `FileExistsError` if `keys.env` exists and not `force`
  - `issuer_key_sql(private_jwk: dict) -> str` — deactivates active rows in `portauth_signing_keys`, upserts this key active
  - CLI: `python -m portauth_chain.keys generate [--out .portauth] [--force]`, `python -m portauth_chain.keys issuer-sql`
  - `tokens.sign(claims: dict, private_jwk: dict) -> str` (header `{"typ":"JWT","alg":"ES256","kid":...}`); `tokens.decode_unverified(token: str) -> dict`

- [ ] **Step 1: Install deps** — `requirements.txt`: `PyJWT[crypto]==2.10.1`, `cryptography==44.0.0`, `tzdata==2024.2`. Run `python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt`. Expected: installs cleanly.
- [ ] **Step 2: Write failing tests** in `tests/test_keys.py`:
  - `test_env_roundtrip_loads_same_key`: `load_private_jwk("coordinator", {env_var("coordinator"): encode_env_value(jwk)}) == jwk`
  - `test_missing_env_var_names_variable`: `KeyConfigError` message contains `"PORTAUTH_KEY_AP"`
  - `test_garbled_env_value_does_not_echo_value`: value `"not-base64!!secret"` → `KeyConfigError`, `"secret" not in str(err)`
  - `test_public_jwk_has_no_private_part`: `"d" not in public_jwk(jwk)`
  - `test_generate_key_files_writes_five_keys_and_refuses_overwrite`: temp dir → 5 `export PORTAUTH_KEY_` lines, 5 JWKS files without `"d"`; second call raises `FileExistsError`; `force=True` succeeds
  - `test_signed_token_verifies_with_public_key`: `jwt.decode(sign(claims, jwk), key=ECAlgorithm.from_jwk(public), algorithms=["ES256"], options={"verify_aud": False})["sub"] == claims["sub"]`
  - `test_issuer_key_sql_activates_only_this_key`: SQL contains `UPDATE portauth_signing_keys SET active = FALSE`, the kid, and no `'` inside the JSON literals
  - `test_repository_contains_no_private_keys`: for every file from `git ls-files`, content contains none of `"PRIVATE KEY"`, `PORTAUTH_KEY_` followed by `=`, or a JWK private member regex `"d"\s*:\s*"`
- [ ] **Step 3: Run** `.venv/Scripts/python -m unittest tests.test_keys -v` → FAIL (module missing).
- [ ] **Step 4: Implement** `keys.py` and `tokens.py` (generate via `cryptography` `ec.generate_private_key(ec.SECP256R1())`, export with PyJWT `ECAlgorithm.to_jwk(..., as_dict=True)`).
- [ ] **Step 5: Run** the same command → PASS; full suite `python -m unittest discover -s tests` still green.
- [ ] **Step 6: Commit** `feat(credentials): generate and load signing keys from env (W2.3)`.

### Task 2: Root credential profile (W2.1)

**Files:**
- Create: `docs/credential-profiles.md`, `docs/examples/root-credential.json`
- Modify: `portauth_chain/profiles.py`
- Test: `tests/test_profiles.py`

**Interfaces:**
- Consumes: identity constants created in Task 1.
- Produces:
  - `BUYER_ISSUER_ID = "http://portauth-issuer:3100"`, `BUYER_AUDIENCE = "http://portauth-engine:3200"`
  - `AGENTS = {"coordinator": "agent:buyer-coordinator", "procurement": "agent:buyer-procurement", "ap": "agent:buyer-ap", "payments": "agent:buyer-payments"}`
  - `OPERATIONS = ("purchase_order:write_line", "vendor_bill:post", "vendor_payment:register", "vendor_order:submit", "vendor_remittance:send")`
  - `APPROVED_VENDORS = ("V-VENDOR",)`, `ROOT_AMOUNT_CAP = 12000`, `CURRENCY = "USD"`, `EXPIRY_TZ = "America/Chicago"`, `EXPIRY_HOUR = 17`
  - `KNOWN_CONSTRAINT_TYPES` (the six PortAuth types)
  - `@dataclass(frozen=True) AuthorizationContext(po_id: str, line_id: str, original_price: float, currency: str)`; `DEMO_CONTEXT = AuthorizationContext("P00001", "1", 1000.0, "USD")`
  - `next_friday_expiry(now: datetime) -> datetime` (aware UTC result)
  - `authorization_context_constraints(ctx) -> list[dict]`: StringPattern exact `authorizationContext.poId`; StringPattern exact `authorizationContext.lineId`; Numeric `eq` `authorizationContext.originalPrice` (with `currency`); Enumerated `authorizationContext.currency` allowed `[ctx.currency]`
  - `root_claims(ctx: AuthorizationContext, now: datetime) -> dict` — keys `iss, sub, aud, jti, permissions, constraints, iat, nbf, exp` (ints for times); constraints = Enumerated `vendorRef` allowed `APPROVED_VENDORS`, Numeric `amount lte 12000 USD`, then the four context constraints
  - `request_context(ctx, action: str, **fields) -> dict` — `{"action", "resource": f"/purchase-orders/{po}/lines/{line}", "authorizationContext": {"poId","lineId","originalPrice","currency"}, **fields}`

- [ ] **Step 1: Failing tests** in `tests/test_profiles.py`:
  - `test_root_matches_documented_example`: with `now = 2026-10-15T15:00Z`, `root_claims(DEMO_CONTEXT, now)` minus `jti, iat, nbf` equals `docs/examples/root-credential.json` minus the same keys
  - `test_root_grants_every_operation_and_cap`: permissions == `list(OPERATIONS)`; one Numeric `amount lte 12000`
  - `test_every_root_constraint_is_typed`: each `type in KNOWN_CONSTRAINT_TYPES`
  - `test_root_carries_authorization_context`: exact fields `authorizationContext.poId == "P00001"`, `.lineId == "1"`, `.originalPrice eq 1000.0`, `.currency allowed ["USD"]`
  - `test_expiry_thursday_is_next_day`: `2026-10-15T15:00Z` → `2026-10-16T22:00Z`
  - `test_expiry_friday_before_five_is_same_day`: `2026-10-16T21:59Z` → `2026-10-16T22:00Z`
  - `test_expiry_friday_at_or_after_five_rolls_a_week`: `2026-10-16T22:00Z` → `2026-10-23T22:00Z`
- [ ] **Step 2: Run** `python -m unittest tests.test_profiles -v` → FAIL.
- [ ] **Step 3: Implement** `profiles.py`; write `docs/examples/root-credential.json` (decoded payload for the fixed `now`) and the root section of `docs/credential-profiles.md` (table: constraint · type · field · value · why; plus "Context fields each action must send").
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(credentials): root credential profile (W2.1)`.

### Task 3: Attenuation check and delegation profiles d1–d3 (W2.2)

**Files:**
- Create: `portauth_chain/attenuation.py`
- Modify: `portauth_chain/profiles.py`, `docs/credential-profiles.md`
- Test: `tests/test_attenuation.py`, `tests/test_profiles.py`

**Interfaces:**
- Consumes: `root_claims`, `AGENTS`, `OPERATIONS` from Task 2.
- Produces:
  - `check_attenuation(parent: dict, child: dict) -> str | None` — `None` when child is no wider; else the reason. Rules per PortAuth `delegationVerifier.js` (permissions ⊆; every parent constraint has a same-target child constraint — same `type` and same `id` if either has one, else same `field`; Numeric same operator and tighter by operator; Enumerated `allowed` ⊆ and `denied` ⊇; StringPattern same `matchType`, exact equal / prefix `startswith` / suffix `endswith` / restricted_glob equal; Temporal from not earlier, until not later, days ⊆; Cumulative/Usage same `period`/`scope`, limit ≤; unknown parent type → reason) **plus** child `exp` ≤ parent `exp`.
  - `PRICE_INCREASE_CAP_PCT = 5`, `PAYMENT_AMOUNT_CAP = 8000`, `PAYMENT_JOURNALS = ("BNK1",)`, `PAYMENT_WINDOW = timedelta(minutes=30)`
  - `delegate(parent: dict, child_agent: str, permissions: Sequence[str], constraints: list[dict], now: datetime, exp: int | None = None) -> dict` — sets `iss = parent["sub"]`, `delegatedFrom = parent["jti"]`, same `aud`, new `jti`, `exp = min(exp or parent exp, parent exp)`
  - `d1_claims(root: dict, now) -> dict` — to procurement; all root permissions; root constraints + Numeric `priceIncreasePct lte 5`
  - `d2_claims(d1: dict, now) -> dict` — to ap; permissions `vendor_bill:post, vendor_payment:register, vendor_remittance:send`; d1 constraints unchanged
  - `d3_claims(d2: dict, now) -> dict` — to payments; permissions `vendor_payment:register, vendor_remittance:send`; `amount lte 8000`; adds Enumerated `journalCode` allowed `["BNK1"]`; `exp = min(parent exp, now + 30 min)`

- [ ] **Step 1: Failing tests** — `tests/test_attenuation.py`: one allow and one widen case per constraint type (`test_numeric_raised_limit_is_wider`, `test_numeric_operator_change_is_wider`, `test_enumerated_added_value_is_wider`, `test_enumerated_removed_denied_is_wider`, `test_string_exact_change_is_wider`, `test_string_prefix_refinement_is_narrower`, `test_temporal_added_day_is_wider`, `test_cumulative_raised_limit_is_wider`, `test_usage_scope_change_is_wider`, `test_dropped_constraint_is_wider`, `test_added_permission_is_wider`, `test_later_expiry_is_wider`, `test_identical_child_is_not_wider`). `tests/test_profiles.py`: `test_d1_no_wider_than_root`, `test_d2_no_wider_than_d1`, `test_d3_no_wider_than_d2` (each `assertIsNone(check_attenuation(parent, child))`), `test_links_continue` (`child["iss"] == parent["sub"]`, `child["delegatedFrom"] == parent["jti"]`), `test_d3_window_is_thirty_minutes`, `test_d3_never_outlives_parent` (parent `exp = now + 10 min` → d3 `exp == parent exp`), `test_d3_caps_payment_at_8000_and_bnk1`.
- [ ] **Step 2: Run** `python -m unittest tests.test_attenuation tests.test_profiles -v` → FAIL.
- [ ] **Step 3: Implement** `attenuation.py` and the d1–d3 builders; add d1–d3 sections to `docs/credential-profiles.md` (who → whom, permissions removed, constraints added/tightened, expiry rule).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(credentials): delegation profiles d1-d3 with attenuation check (W2.2)`.

### Task 4: Issuance script (W2.4)

**Files:**
- Create: `portauth_chain/issue_root.py`
- Modify: `README.md` (section "Issue the buyer root")
- Test: `tests/test_issue_root.py`

**Interfaces:**
- Consumes: `root_claims`, `request_context`, `DEMO_CONTEXT`, `AGENTS` (Task 2); `agents.procurement_demo.PortAuthClient` and `PortAuthError` (existing, reused for `/evaluate`).
- Produces:
  - `issue_request(claims: dict) -> dict` → `{"agentId", "audience", "permissions", "constraints", "validFrom", "validUntil"}` (ISO 8601 `Z`)
  - `issue_root(ctx, now, issuer_url: str, issuer_key: str, opener=urllib.request.urlopen) -> dict` → issuer response (`credentialId`, `credential`, …); raises `PortAuthError` on HTTP or connection failure
  - `root_permit_context(ctx) -> dict` → `request_context(ctx, "purchase_order:write_line", vendorRef="V-VENDOR", amount=10490.0)`
  - `main(argv=None) -> int` — env `PORTAUTH_ISSUER_URL` (default `http://localhost:3100`), `PORTAUTH_ISSUER_KEY` (default `dev-issuer-key-change-me`), `PORTAUTH_ENGINE_URL` (default `http://localhost:3200`); writes `.portauth/root.jwt` (mode 600), then evaluates with presenter `AGENTS["coordinator"]`; prints decision and `auditRecordId`; returns 0 only on `allow`.

- [ ] **Step 1: Failing tests** in `tests/test_issue_root.py` (stub opener, `PortAuthClient` patched as in existing tests):
  - `test_issue_request_matches_root_profile`: permissions/constraints equal `root_claims` ones; `audience == BUYER_AUDIENCE`; `validUntil` is the Friday expiry
  - `test_issue_root_sends_bearer_and_body`: request URL ends `/credentials/issue`, header `Authorization: Bearer k`, body equals `issue_request(...)`
  - `test_main_returns_zero_when_engine_allows` (stub evaluate → `{"decision":"allow","auditRecordId":"a1"}`; output contains `a1`; root file written)
  - `test_main_returns_one_on_deny` / `test_main_returns_one_when_engine_unreachable` (root file still written)
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**; README section: install deps, `python -m portauth_chain.keys generate`, `source .portauth/keys.env`, install the issuer key (`python -m portauth_chain.keys issuer-sql | docker compose -f portauth-docker-compose.yml exec -T postgres psql -U postgres -d portauth`, then restart the engine to drop its JWKS cache), register buyer (`scripts/setup_portauth_demo.sh` pattern with `trustedForPermissions = OPERATIONS`), `python -m portauth_chain.issue_root`.
- [ ] **Step 4: Run** → PASS. **Live check (needs Docker + PortAuth at the pinned commit):** `python -m portauth_chain.issue_root` prints `allow` on first run — record result in the PR; not runnable on the authoring machine.
- [ ] **Step 5: Commit** `feat(credentials): issue and verify buyer root (W2.4)`.

### Task 5: Chain header codec and valid chain fixture (W2.5)

**Files:**
- Create: `portauth_chain/header.py`, `portauth_chain/fixtures.py`
- Test: `tests/test_fixtures.py`

**Interfaces:**
- Consumes: `tokens.sign/decode_unverified`, `kid_for` (Task 1); `root_claims`, `d1_claims`–`d3_claims` (Tasks 2–3).
- Produces:
  - `MAX_CHAIN_HEADER_BYTES = 32 * 1024`; `encode_chain(credentials: list[str]) -> str` (base64url of compact JSON array, no padding); `decode_chain(value: str) -> list[str]` (raises `ValueError` on non-base64url or non-list-of-str)
  - `Signers = Mapping[str, dict]` (key name → private JWK)
  - `build_valid_chain(signers: Signers, ctx: AuthorizationContext, now: datetime, root_token: str | None = None) -> list[str]` → `[root, d1, d2, d3]`; root signed by `buyer_issuer` unless `root_token` given (then its decoded claims are the parent)
  - `CONTEXT_FIELDS = ("authorizationContext.poId", "authorizationContext.lineId", "authorizationContext.originalPrice", "authorizationContext.currency")`

- [ ] **Step 1: Failing tests**: `test_valid_chain_has_four_credentials`; `test_authorization_context_is_byte_identical` — for each link, `json.dumps([c for c in constraints if c["field"] in CONTEXT_FIELDS], sort_keys=True, separators=(",", ":")).encode()` is equal across all four; `test_valid_chain_passes_oracle` (oracle → `None`); `test_chain_header_roundtrip`; `test_decode_chain_rejects_non_base64url`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `header.py`, `build_valid_chain`, and `tests/chain_oracle.py`: `diagnose(credentials, public_jwks: Mapping[str, dict] (iss → JWK), audience: str, now: datetime) -> str | None`, checking in PortAuth order: header size (`chain_too_large`) → per link: 3-part JWT (`credential_incomplete`), signature with `public_jwks[iss]` (`signature_invalid`; unknown iss → `issuer_untrusted` at link 0, `delegation_chain_broken` after), `nbf/exp` (`credential_expired`), `aud` (`audience_mismatch`), continuity (`delegation_chain_broken`), `check_attenuation` (`delegation_widened`) → leaf constraint types (`constraint_unknown`).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(credentials): valid four-credential chain fixture (W2.5)`.

### Task 6: Deny fixtures (W2.6)

**Files:**
- Modify: `portauth_chain/fixtures.py`
- Test: `tests/test_fixtures.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) DenyFixture(name: str, proves: str, expected_error: str, build: Callable[[Signers, AuthorizationContext, datetime], list[str]])`
  - `DENY_FIXTURES: tuple[DenyFixture, ...]` — exactly these 13:

| name | mutation | expected_error |
| --- | --- | --- |
| `widen_added_permission` | d3 adds `purchase_order:write_line` | `delegation_widened` |
| `widen_raised_amount_cap` | d2 `amount lte 15000` | `delegation_widened` |
| `widen_added_vendor` | d1 vendors + `V-OTHER` | `delegation_widened` |
| `widen_dropped_constraint` | d2 drops `priceIncreasePct` | `delegation_widened` |
| `widen_changed_po` | d1 `poId` exact `P00002` | `delegation_widened` |
| `widen_changed_original_price` | d2 `originalPrice eq 1100` | `delegation_widened` |
| `expired` | d3 re-signed `exp = now − 60 s` | `credential_expired` |
| `wrong_audience` | root `aud = "urn:portauth:receiver:unknown"` | `audience_mismatch` |
| `broken_link` | d2 `delegatedFrom` = new UUID | `delegation_chain_broken` |
| `bad_signature` | d1 signed with procurement key under coordinator `kid` | `signature_invalid` |
| `malformed` | d2 = `"not-a-jwt"` | `credential_incomplete` |
| `oversized` | d3 `vendorRef` constraint adds `denied` of 1500 generated refs | `chain_too_large` |
| `unsupported_constraint` | d3 adds `{"type": "GeoFenceConstraint", "field": "geo"}` | `constraint_unknown` |

  - `write_fixtures(out_dir: Path, signers: Signers, ctx, now) -> list[Path]` → `valid.json` and `deny/<name>.json`, each `{"proves", "expectedError", "credentials"}`
  - CLI `python -m portauth_chain.fixtures [--out .portauth/fixtures]` (loads keys via `load_private_jwk`)

- [ ] **Step 1: Failing tests**: `test_at_least_ten_deny_fixtures`; `test_six_widening_fixtures`; `test_each_fixture_proves_one_line` (non-empty, no `\n`); `test_each_deny_fixture_fails_for_its_stated_reason` (subTest per fixture: `diagnose(...) == fixture.expected_error`); `test_oversized_exceeds_header_limit`; `test_write_fixtures_writes_every_fixture` (temp dir, 14 files).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the registry and writer.
- [ ] **Step 4: Run** full suite `python -m unittest discover -s tests -v` → all PASS.
- [ ] **Step 5: Commit** `feat(credentials): deny fixtures (W2.6)`.

### Task 7: Final verification

- [ ] Full suite green; `git ls-files | xargs grep -lE "PRIVATE KEY|\"d\"\s*:\s*\""` prints nothing.
- [ ] Map each W2 card's "Done when" to a named test or artifact in the PR description; flag W2.4 live check as pending Docker.
