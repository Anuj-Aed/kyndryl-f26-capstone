# Agentic Procurement at Scale

This repository contains the first full-environment evolutionary prototype for procurement authorization. It assembles Odoo Community 19, PostgreSQL, the PortAuth issuer and engine, and the OPA sidecar in one local Docker Compose stack. It seeds a small procurement scenario in Odoo and demonstrates the live PortAuth decision flow through the CLI.

The current increment seeds and verifies Odoo purchase-order data, but the Odoo purchase-order operation is not yet wired to call PortAuth. The live authorization demonstration updates the CLI's in-memory sample order. An LLM, email parser, vendor service, frontend, and Odoo-side PortAuth enforcement remain later increments.

## Prerequisites

- Docker Desktop with Docker Compose v2
- Git, `curl`, and Python 3.10+
- Ports `8069`, `8181`, `3100`, and `3200` available on localhost

The CLI demo needs no Python packages. The buyer credential tooling and the test suite need `requirements.txt` (see below). Docker downloads the pinned Odoo, PostgreSQL, OPA, and Node base images. On ARM hosts, the pinned OPA image is `linux/amd64` and Docker Desktop must provide emulation.

## One-command environment setup

From the repository root:

```bash
./scripts/setup_environment.sh
```

The setup script:

1. Fetches and verifies PortAuth commit `53328ce3a28e958316da378c9d97dbccdb974234`.
2. Builds the issuer and engine from source whose contents are checked against the tracked SHA-256 manifest.
3. Starts all six services and waits for healthy status.
4. Installs or upgrades the `portauth_odoo` module in the `portauth_test` database.
5. Seeds the vendor, products, supplier prices, draft purchase order `PO-1001`, and its standard-keyboard line.
6. Issues a fresh local credential allowing `purchase_order:substitute` with `proposedPrice <= 100`.

The setup is repeatable and does not delete volumes. Module upgrades restore the canonical demo records without creating duplicates. The credential is stored in the ignored `.portauth/demo-credential.jwt` file with mode `600` and expires according to PortAuth's configured TTL (24 hours by default). Rerun setup to issue a fresh credential.

## Full smoke test

```bash
./scripts/smoke_test_environment.sh
```

The smoke test verifies all six Compose services, their health endpoints, the mounted OPA policy evaluation, the Odoo seed records and duplicate checks, the Python test suite, and live PortAuth authorization:

- `$80` substitution: PortAuth returns `allow`; the CLI exits `0` and updates its sample order.
- `$120` substitution: PortAuth returns HTTP `200` with `decision: deny`; the CLI exits `1` and leaves its sample order unchanged.

The denial is evaluated by PortAuth's `/evaluate` endpoint. The CLI does not replace PortAuth with a local price comparison.

## Manual CLI demonstration

After setup, run:

```bash
python3 -m agents.procurement_demo "Ergonomic keyboard" 80
python3 -m agents.procurement_demo "Premium keyboard" 120
```

The first command prints `APPROVED` and an updated order. The second prints `BLOCKED` and the original order. A failed credential verification, unavailable engine, malformed response, or missing decision also fails closed.

## Buyer credentials (WBS 2)

The four-credential buyer chain (root, then d1–d3) is defined in [`portauth_chain/profiles.py`](portauth_chain/profiles.py). A decoded root is in [`examples/root-credential.json`](examples/root-credential.json). The PortAuth version it targets and the limits that shaped it are in [BASELINE.md](BASELINE.md). The Compose stack already builds PortAuth at that commit.

Install the Python dependencies:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Generate the buyer issuer key and the four agent keys. They go to the ignored `.portauth/keys.env`, and the public JWKS goes to `.portauth/jwks/`. Load the keys into your shell:

```bash
.venv/bin/python -m portauth_chain.keys generate
source .portauth/keys.env
```

Make the PortAuth issuer sign with the buyer key, then restart the engine so it fetches the new JWKS. Run these from the repository root with the stack up:

```bash
.venv/bin/python -m portauth_chain.keys issuer-sql | docker compose exec -T portauth-db psql -U postgres -d portauth
docker compose restart portauth-engine
```

Trust the buyer issuer for the root's operations, then issue the root and check it against the buyer verifier:

```bash
./scripts/register_buyer_issuer.sh
.venv/bin/python -m portauth_chain.issue_root
```

`issue_root` saves the root to `.portauth/root.jwt`. It exits 0 only when the engine returns `allow`.

Write the valid chain and the deny fixtures to `.portauth/fixtures/`. They are built on the live root, because PortAuth treats a root its issuer never stored as revoked, and signed with the agent keys above. Each file carries the presenter and a payment request context:

```bash
.venv/bin/python -m portauth_chain.fixtures --root .portauth/root.jwt
```

The engine cannot verify the delegated links yet. Each `agent:buyer-*` ID must first be registered as a trusted issuer for every root operation, with a `jwksUri` serving its file from `.portauth/jwks/`. That host is not built yet (see BASELINE.md).

## Tests and upstream validation

Repository tests (they need the packages in `requirements.txt`; see above; on Windows, use `.venv\Scripts\python`):

```bash
.venv/bin/python -m unittest discover -s tests -v
```

`tests/test_procurement_demo.py` covers the earlier single-credential prototype: explicit approval, an HTTP-200 denial, an unreachable PortAuth engine, and credential verification failure. Its authorization responses are mocked. The two demo commands above are the live integration check against the real PortAuth engine.

The other files are not all unit tests. `test_profiles.py` runs the profile builders and the attenuation check together. `test_fixtures.py` signs whole chains and checks them with an offline stand-in for the engine. Those are component tests. The unit test submitted for this assignment is described below.

The pinned PortAuth commit was validated independently before integration: engine tests passed **114/114**, issuer tests passed **3/3**, and the official PortAuth Compose smoke flow passed **20/20**. The upstream lockfiles currently report six production dependency advisories (one critical, one high, and four moderate) during `npm ci`; this is recorded as an upstream development-stack risk and has not been silently changed.

## Unit test: `check_attenuation`

### Unit under test

The unit is one function: `check_attenuation(parent, child)` in [`portauth_chain/attenuation.py`](portauth_chain/attenuation.py), together with the private rule helpers in that module that it dispatches to. It answers one question. Given the decoded claims of a parent credential and of a delegated child, is the child no wider than the parent?
- If it isn't wider, it returns `None`.
- If it is, it returns a sentence naming the rule that was broken.

Agents run it before they sign a child, so they never mint a delegation PortAuth would reject as `delegation_widened`.

The test file is [`tests/test_attenuation.py`](tests/test_attenuation.py), with 20 tests. These are **outside the test boundary** and are never called by these tests:

| Kept out | Why |
| --- | --- |
| JWT signing and signature checks (`tokens.py`, PyJWT) and key loading (`keys.py`) | The function takes already-decoded claim dicts, so no keys or tokens are needed. |
| The real profiles (`profiles.py` builders such as `d1_claims`) | The tests use a hand-written `PARENT` with one constraint of each type, not the buyer profiles. `test_profiles.py` covers those. |
| Chain structure: `iss`/`sub` continuity, `delegatedFrom`, chain order and depth | Not this function's job. The engine and `tests/chain_oracle.py` check those. |
| The PortAuth engine, network, database, and clock | The function has no I/O and does not read the time. Expiry is compared as two numbers on the claims. |

### How inputs and conditions are controlled

- **Fixed parent.** `PARENT` is a literal dict at the top of the test file. It holds two permissions, `exp = 2000`, and one constraint of each of the six PortAuth types.
- **One change per test.** `child_with(...)` deep-copies `PARENT` and changes one or two named fields. For example, `child_with(constraints={0: {"value": 101}})` raises only the numeric limit from 100 to 101. Any difference in the result therefore comes from that one change.
- **Edge cases as tiny inputs.** Empty lists and malformed constraints use a one-constraint parent built inline in the test, so nothing else can affect the outcome.
- **Deterministic.** There is no randomness, time, I/O, or shared mutable state. `PARENT` is never changed because `child_with` deep-copies it.

### What is inspected

The tests inspect only the return value.
- `assertIsNone(...)` means the child was accepted.
- `assertWider(child, fragment)` first asserts the result is not `None`, so the child was rejected. It then asserts the reason contains `fragment`, which shows the *right rule* fired.

A child rejected for the wrong reason fails the test. One example would be a reason saying "dropped" when the limit was raised.

### Each test: expected result and how it is checked

Notation: "→ `None`" means accepted, checked with `assertIsNone`. "→ reason containing *x*" means rejected, checked with `assertIsNotNone` plus `assertIn(x, reason)`.

| Test | Input (change from `PARENT`) | Expected result |
| --- | --- | --- |
| `test_identical_child_is_not_wider` | none | → `None` |
| `test_tighter_child_is_not_wider` | fewer permissions, earlier `exp`, six of the seven constraints tightened, one extra constraint | → `None` |
| `test_added_permission_is_wider` | adds `a:delete` | → reason containing `a:delete` |
| `test_dropped_constraint_is_wider` | removes the `po` constraint | → reason containing `dropped` |
| `test_numeric_raised_limit_is_wider` | `amount lte 100` → `101` | → reason containing `raised` |
| `test_numeric_operator_change_is_wider` | `lte` → `gte` | → reason containing `Operator` |
| `test_numeric_eq_change_is_wider` | `eq 10` → `eq 11` | → not `None` |
| `test_enumerated_added_value_is_wider` | allowed + `v3` | → reason containing `v3` |
| `test_enumerated_removed_denied_is_wider` | denied `[v9]` → `[]` | → reason containing `v9` |
| `test_string_exact_change_is_wider` | exact `P1` → `P2` | → reason containing `po` |
| `test_string_prefix_shortened_is_wider` | prefix `/po/` → `/p` | → reason containing `path` |
| `test_temporal_added_day_is_wider` | days + `Sat` | → reason containing `Sat` |
| `test_temporal_earlier_start_is_wider` | from `09:00` → `08:00` | → reason containing `08:00` |
| `test_cumulative_raised_limit_is_wider` | `maxAmount 500` → `501` | → reason containing `501` |
| `test_usage_scope_change_is_wider` | scope `credential` → `agent` | → reason containing `Scope` |
| `test_later_expiry_is_wider` | `exp 2000` → `2001` | → reason containing `expir` |
| `test_empty_parent_allow_list_admits_nothing` | parent `allowed: []`, child `allowed: ["x"]` | → not `None` |
| `test_empty_parent_days_admit_no_days` | parent `daysOfWeek: []`, child `["Mon"]` | → not `None` |
| `test_malformed_constraint_is_rejected_not_raised` | three subtests: missing `operator`, non-numeric `maxAmount`, missing `pattern` | → reason containing `malformed` and **no exception** |
| `test_unknown_parent_type_cannot_be_attenuated` | parent constraint type `GeoFenceConstraint` | → not `None` |

### Run

```bash
.venv/bin/python -m unittest tests.test_attenuation -v
```

Recorded result on 2026-10-15 (Python 3.11, Windows): `Ran 20 tests in 0.002s — OK`. Every row above passed.

### Two design decisions that help

**Easier to control: the check takes plain decoded claims, not tokens or a live engine.** Signing lives in `tokens.py`, keys in `keys.py`, and verification in PortAuth. `check_attenuation` only compares two dicts. So a test can state one exact condition as data and change nothing else. `test_numeric_raised_limit_is_wider` is `child_with(constraints={0: {"value": 101}})`: a one-unit change to one field, with no keys, Docker, or network.

This catches errors early. The whole file runs in milliseconds on any machine, and a failure points to one rule. A wrong rule would otherwise surface only after the full stack was running, as an unexplained `delegation_widened` from the engine.

**Easier to observe: the function returns the reason, not just true or false.** A `None`-or-sentence result names the broken rule and the offending value, and `assertWider` checks that text. `test_enumerated_added_value_is_wider` therefore checks both that the child is rejected and that the reason names `v3`.

This catches errors early. A bug that rejects for the wrong reason would pass a boolean test, but it fails here. A bug that *accepts* a widening shows up as a plain `None` where a reason was expected.

### Failures found, and next steps

1. **The empty-list tests failed** against the first version of the function: it returned `None` and accepted the widening. Python treats `[]` as false, so `if child.get("allowed") and parent.get("allowed")` skipped the comparison when the parent's list was empty. PortAuth is JavaScript, where `[]` is true, so the engine would have rejected the child. **Fix:** compare with `is not None`. Both tests now pass.
2. **`test_malformed_constraint_is_rejected_not_raised` errored** on its first run with `KeyError: 'operator'`, `ValueError: could not convert string to float: 'lots'` and `KeyError: 'pattern'`. A delegator would crash mid-mint rather than refuse. **Fix:** a rule that cannot read its constraint now returns `malformed constraint (...)` (fail closed). The test now passes.
3. **Still open:**
   - The function is deliberately stricter than PortAuth in two places. It rejects `restricted_glob` refinements PortAuth would accept, and it rejects malformed constraints PortAuth would skip. This is safe: it can only refuse a child, never let a wider one through.
   - **Next step:** run the same widening cases against the real engine once agent issuers are registered (see BASELINE.md, "Open gap"), to confirm the mirror and the engine agree on every row.

## Integration test: minting, signing, transport and verification of a delegation chain

### Components under test and how they interact

[`tests/test_chain_integration.py`](tests/test_chain_integration.py) sends a real buyer chain through five components, in the order an agent and a receiver use them:

```
profiles ──claims──▶ tokens.sign ──JWTs──▶ header.encode_chain ──X-PortAuth-Chain──▶ header.decode_chain
   ▲                     ▲                                                              │
 keys (signer loaded from env)                                       tokens.decode ◀────┘
                                                                          │
                                                          attenuation.check_attenuation (link by link)
```

| Component | Role in the interaction |
| --- | --- |
| `profiles` (`root_claims`, `d1_claims`–`d3_claims`) | Mints each credential's claims from its parent's claims |
| `keys` (`encode_env_value` → `load_private_jwk`, `public_jwk`) | Supplies each agent's signing key from the environment, and the public key the receiver checks with |
| `tokens` (`sign`, `decode_unverified`) | Turns claims into an ES256 JWT, and back again on the receiving side |
| `header` (`encode_chain`, `decode_chain`) | Carries the four JWTs in one header, under the 32 KiB limit |
| `attenuation` (`check_attenuation`) | Receiver side: checks each decoded child against its decoded parent |

These tests are not unit tests. Every assertion depends on data that has crossed at least one boundary between these components. The PortAuth engine, the network, the issuer service and Odoo stay outside. Signatures are checked with PyJWT against the public key from `keys`, as the engine would check them with JWKS.

### How inputs and conditions are controlled

- **Keys.** Each test makes five new P-256 keys and passes them through an injected `environ` dict: `load_private_jwk(name, environ)`. Real environment variables and `.portauth/keys.env` are never read.
- **Time.** Every builder takes `now` as an argument, and the tests fix it at `2026-10-15T15:00Z`. Expiry and the 30-minute window are therefore the same on every run.
- **Faults.** Each fault is injected at one named point: d2's cap is raised before signing, a child is edited after its parent was signed, or the wrong agent's key signs link 1. Every other component runs unchanged.

### What is inspected, hop by hop

Each test checks the chain at several points, not only at the end, so a failure shows *which boundary* broke:

1. **After transport:** header length < 32 KiB, and `decode_chain(header)` returns exactly the tokens that were sent.
2. **After signing:** each link verifies with the public key of the agent expected to sign it (a per-link list of `True`/`False`).
3. **After decoding:** the decoded claims equal the minted claims, types included (`originalPrice` is still a float).
4. **Link structure:** each child's `iss` and `delegatedFrom` equal its parent's `sub` and `jti`.
5. **Final verdict:** a per-link list of `check_attenuation` results, with `None` meaning accepted.

### Each test: expected result and how it is checked

| Test | Condition | Intermediate observations (expected) | Final result (expected) |
| --- | --- | --- | --- |
| `test_minted_chain_survives_signing_and_transport` | Normal root → d1 → d2 → d3 | Header < 32 KiB and identical tokens out (`assertEqual(received, tokens)`). Signatures `[True]*4`. Decoded claims `== minted`. `originalPrice` is a `float`. Links continue. | `attenuation_by_link == [None, None, None]` |
| `test_widened_link_is_located_at_its_index` | AP raises its `amount` cap to 15000 before signing d2 | Signatures `[True]*4`, which rules out crypto and encoding | `reasons[0]` is `None`; `reasons[1]` contains `raised limit from 12000 to 15000`; `reasons[2]` is `None`. The fault is in the d1→d2 link only. |
| `test_child_edits_after_parent_is_signed_do_not_leak_into_parent` | The root is signed, then the coordinator adds `V-OTHER` to its child d1 | The in-memory root and the received root both still allow only `["V-VENDOR"]`; received d1 allows `["V-VENDOR", "V-OTHER"]` | `check_attenuation(root, d1)` names `V-OTHER` |
| `test_wrong_signer_is_caught_at_signature_stage_not_attenuation` | Procurement's key signs link 1, which belongs to the coordinator | `attenuation_by_link == [None, None, None]`: the claims alone would pass | Signatures `== [True, False, True, True]`: the fault is located at link 1 |

Every check is a direct `assertEqual`, `assertIsNone` or `assertIn` of the observed value against the expected value in this table.

### Run

```bash
.venv/bin/python -m unittest tests.test_chain_integration -v
```

Recorded result on 2026-10-15 (Python 3.11, Windows): `Ran 4 tests in 0.028s — OK`.

### Risk in the interaction, and two design decisions

**Likely risk: shared state between parent and child.** `d1_claims` builds a child from its parent's constraint dicts. If the child reuses those dict objects, an agent that edits its child before signing also edits the parent it holds in memory. The parent and child then agree with each other, so the widening is invisible to `check_attenuation` on the minting side. Only the receiver, comparing against the root that was actually signed, can tell, and the minting agent believes it delegated correctly.

**Decision that makes conditions easier to control: keys are read from an injectable mapping, and builders take `now` as an argument.** `load_private_jwk(name, environ=os.environ)` and `d3_claims(parent, now)` let the test supply throwaway keys and a fixed clock, with no `.portauth/keys.env`, real environment, or running stack. In `test_minted_chain_survives_signing_and_transport`, this makes `assertEqual(decoded, minted)` exact on every run: expiry, `nbf` and keys are known. A difference at that hop can only come from signing or decoding, not from a clock tick or a stale key.

**Decision that makes the interaction easier to observe: each hop's format is plain and inspectable without the next component.** The header is base64url of a JSON array of compact JWTs. Each JWT payload decodes without a key (`decode_unverified`). `check_attenuation` returns a reason, not a boolean. A test can therefore take a snapshot after transport, after signing, after decoding, and per link. In `test_widened_link_is_located_at_its_index`, the signature list `[True]*4` rules out crypto and encoding. The attenuation list then names the exact link (index 1, d1→d2), the rule, and both values (12000 → 15000). The failure is located without a debugger.

### Failures found, and next steps

1. **The aliasing risk above was a real bug.** The first version of `delegate()` shallow-copied constraint dicts. The deny fixture `widen_added_vendor` in `test_fixtures.py`, also an integration-level test, came back *accepted* (`None != 'delegation_widened'`). **Fix:** `delegate()` now deep-copies the constraints it is given.
   - To show the new test catches this bug, the shallow copy was put back and the file was run again: `FAILED (failures=1, errors=1)`. The fix was then restored.
   - `test_child_edits_after_parent_is_signed_do_not_leak_into_parent` failed at its **intermediate** check: the in-memory root's allowed vendors were `['V-VENDOR', 'V-OTHER'] != ['V-VENDOR']`. That locates the leak in minting (`profiles`), before signing or transport.
   - `test_widened_link_is_located_at_its_index` errored instead of reporting a reason. Raising d2's cap had also raised d1's and the root's, so `reasons[1]` was `None`. The widening had disappeared, which is exactly the danger.
   - With the fix in place, all 4 tests pass.
2. **Not yet covered:** the real PortAuth engine as the receiver. Here the receiver side is `decode_chain` + PyJWT + `check_attenuation`, not `/evaluate/batch`. **Next step:** once agent issuers are registered and their JWKS is hosted (BASELINE.md, "Open gap"), post the same chains to the engine and confirm it returns the same verdict at the same link.

## Service operations

```bash
docker compose ps
docker compose logs -f portauth-engine
docker compose logs -f odoo
```

Stop the stack while preserving local data:

```bash
docker compose stop
```

For a deliberate clean reset that permanently removes the local Odoo and PortAuth database volumes:

```bash
docker compose down -v
```

Run setup again after a reset. The reset command is destructive and is not used by the normal setup path.

## Pinned environment

The exact PortAuth source revision and immutable image references are maintained in [docker-compose.yml](/Users/anujaedavelli/kyndryl-f26-capstone/docker-compose.yml) and [scripts/fetch_portauth.sh](/Users/anujaedavelli/kyndryl-f26-capstone/scripts/fetch_portauth.sh). The PortAuth source-integrity manifest is [docker/portauth/source.sha256](/Users/anujaedavelli/kyndryl-f26-capstone/docker/portauth/source.sha256).

All host-published services bind to localhost only. The Compose credentials and signing keys are development-only values and must not be used beyond a local laptop.

## Assignment handoff checklist

Group repository URL: <https://github.com/Anuj-Aed/kyndryl-f26-capstone>

After the group reviews the final prototype:

1. Commit and push the full-environment implementation.
2. Move or recreate the required `software-prototype` tag on the final submitted commit only if the instructor permits replacing the existing submission tag.
3. Create `GroupName_SoftwarePrototype.pdf` containing the group repository URL.
4. Confirm whether the grading folder is **Project Documentation** or **Project Management**, because the assignment wording names both.
5. Upload the PDF to the confirmed Teams folder before the Canvas deadline.
