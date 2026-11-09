# Simulation development handoff

For browser-based testing of the hosted Caldwell, Brenner, and guided-demo
websites, start with [UAT_README.md](UAT_README.md). It contains the live URLs,
role logins, exact test cases, expected results, cleanup, and defect template.

## Product goal and hosted UAT

The product goal is for a business user to issue an agent a bounded credential,
set an outcome such as **Keep keyboard stock replenished**, and let the agent
handle routine exceptions automatically. See [the product goal and first-slice
acceptance criteria](docs/product-goal.md) before changing the guided flow.

The hosted implementation is still a prototype built with assistance from AI
coding tools. The keyboard replenishment UAT path now starts from a grant issued
in Caldwell Odoo and passes that exact grant to a deterministic Python agent
runtime. Brenner supplies a visibly labeled scripted offer. The Controller can
follow up on a denied procurement change under their own Odoo login. See
[UAT_README.md](UAT_README.md) for the tester steps and the acceptance checks
that still need a deployed run before they can be reported as passed. This
slice is a single user-started scenario; it is not a continuous inventory
monitor or a general-purpose autonomous agent.

For the current interactive and agent-first offer simulation work on this branch,
start with [README_HANDOFF.md](README_HANDOFF.md). It covers implementation status,
setup, validation, known limitations and suggested next work.

# SUBMISSIONS
## Progress Check (10/15)
Done:
- Compose stack: Odoo, 2× Postgres, PortAuth issuer + engine (pinned), OPA. Image digests pinned. Seed, setup and smoke scripts.
- W1.3 PortAuth baseline ([`BASELINE.md`](BASELINE.md)).
- W1.2 enforced in CI (`python -m scripts.check_pins`, covering every workflow).
- All 6 WBS 2 cards, offline: profiles, attenuation check, env keys (none in repo), `issue_root`, valid chain, 13 deny fixtures. 77 tests pass.

Not done:
- WBS 1.1 (Compose stack): vendor receiver.
- WBS 1.5: wired, not yet run. `python -m scripts.live_chain_smoke --fast` in `guard.yml` sends 1 permit and 1 deny to the live verifier (≤30 s); confirm the first workflow run. `scripts.fast_smoke` is offline only and is not W1.5.
- WBS 1.4 (Seed data): bill, journals, agent users, API keys.
- Live acceptance (W3.7, W10.1, W10.2) is wired in `.github/workflows/integration.yml` but is pending the Person 1–4 merges; it fails at the dependency check until then. No live end-to-end completion is claimed.
- WBS 2.6: the full deny-fixture engine check is wired into the guarded Linux workflow; it has not been run locally.

## Unit Test
`test_malformed_constraint_is_rejected_not_raised`

- **Unit:** `check_attenuation(parent, child)` in [`portauth_chain/attenuation.py`](portauth_chain/attenuation.py). Returns `None` if the child is not wider, otherwise the reason for failure.
- **Not Covered:** signing, keys, the real profiles, chain structure, PortAuth, the clock.
- **Input:** 3 parents with one bad constraint each, where the child is a copy of parent:
  - Numeric with no `operator`
  - Cumulative with `maxAmount: "lots"`
  - StringPattern with no `pattern`

  One `subTest` each.
- **Expected:** a reason containing `malformed`, and no exception.
- **Check:** `assertIsNotNone(reason)` and `assertIn("malformed", reason)`. An exception errors the test.
- **Run:** `.venv/bin/python -m unittest tests.test_attenuation.AttenuationTests.test_malformed_constraint_is_rejected_not_raised -v`
- **Control:** the function takes plain dicts, not tokens. Each case is a dict literal, with no keys, network or Docker.
- **Observe:** it returns a reason, not a bool. The test can tell "malformed" from "widened" from accepted, and the reason names the cause (`KeyError: 'operator'`).
- **Next:** send the same credentials to the real engine once agent issuers exist.

## Integration Test
 `test_child_edits_after_parent_is_signed_do_not_leak_into_parent`

- **Components:**
  - `profiles` builds d1 from the root.
  - `keys` supplies the signers.
  - `tokens` signs both links.
  - `header` encodes and decodes the chain.
  - `tokens` decodes the links.
  - `attenuation` compares child to parent.
- **Interaction:** root signed → coordinator edits d1 → d1 signed → chain sent → checked.
- **Input:** fresh keys through an injected env; fixed `NOW`. One fault: append `V-OTHER` to d1's vendors after the root is signed.
- **Expected:**
  - in-memory root vendors `["V-VENDOR"]` (intermediate)
  - received root `["V-VENDOR"]` (intermediate)
  - received d1 `["V-VENDOR", "V-OTHER"]` (intermediate)
  - `check_attenuation(root, d1)` names `V-OTHER` (final)
- **Check:** `assertEqual` on the 3 lists, then `assertIn("V-OTHER", ...)`.
- **Run:** `.venv/bin/python -m unittest tests.test_chain_integration.ChainIntegrationTests.test_child_edits_after_parent_is_signed_do_not_leak_into_parent -v` → OK (2026-10-15).
- **Risk:** parent and child share dicts. A child edit then silently changes the parent, and the minting side sees nothing wrong.
- **Control:** `load_private_jwk(name, environ)` and builders that take `now`. Throwaway keys, fixed clock, no stack, so the injected edit is the only variable.
- **Observe:** every hop is plain data: dicts, JWT payloads that decode without a key, a base64url JSON header. The test can compare the root in memory, after transport, and next to the child.
- **Failure:** with the shallow copy put back, the test fails at line 114, the first intermediate check: `['V-VENDOR', 'V-OTHER'] != ['V-VENDOR']`. The root changed before signing, so the bug is in `profiles`, not tokens, header or attenuation. Fix: `delegate()` deep-copies.
- **Next:** run the same case against `/evaluate/batch` and expect `delegation_widened` on link 1.

# Agentic Procurement at Scale

Capstone prototype: agents doing procurement in Odoo under scoped PortAuth credentials. Agent PO-line writes now call PortAuth before changing Odoo. Bill/payment adapters and standing agents remain to build. The original CLI demo changes an in-memory order; the guarded demo below performs real Odoo writes.

## Requirements

- Docker Desktop (Compose v2)
- Git, curl, Python 3.10+
- Free ports 8069, 8181, 3100, 3200

On ARM, the OPA image is amd64 and needs Docker's emulation.

## Setup

```bash
./scripts/setup_environment.sh
```

This builds PortAuth at pinned commit `53328ce`, starts 6 services, installs `portauth_odoo`, seeds `PO-1001`, and writes a 24 h demo credential to `.portauth/demo-credential.jwt`. Safe to rerun.

Python deps for the credential tools and tests (on Windows, use `.venv\Scripts\python`):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Demo

```bash
python3 -m agents.procurement_demo "Ergonomic keyboard" 80    # APPROVED
python3 -m agents.procurement_demo "Premium keyboard" 120     # BLOCKED: PortAuth denies
```

Any PortAuth error also blocks.

The smoke test checks the services, OPA, the seed, the tests, and both demo cases:

```bash
./scripts/smoke_test_environment.sh
```

## Buyer credentials (WBS 2)

One root credential and three delegations (coordinator → procurement → AP → payments), each narrower than its parent.
- Profiles: [`portauth_chain/profiles.py`](portauth_chain/profiles.py)
- Agent wallet and delegator: [`docs/agent-wallet.md`](docs/agent-wallet.md)
- Example root: [`examples/root-credential.json`](examples/root-credential.json)
- PortAuth findings: [`BASELINE.md`](BASELINE.md)

With the stack up:

```bash
.venv/bin/python -m portauth_chain.keys generate          # 5 keys → .portauth/keys.env (gitignored)
source .portauth/keys.env
.venv/bin/python -m portauth_chain.keys issuer-sql | docker compose exec -T portauth-db psql -U postgres -d portauth
docker compose restart portauth-engine                    # reload issuer keys
./scripts/register_buyer_issuer.sh
.venv/bin/python -m portauth_chain.issue_root             # exit 0 = engine allowed the root
.venv/bin/python -m portauth_chain.fixtures --root .portauth/root.jwt   # valid + 13 deny chains → .portauth/fixtures/
```

For a real guarded PO-line demo with matching Odoo identifiers, agent registration, and public JWKS hosting:

```bash
bash scripts/setup_guard_demo.sh
source .portauth/keys.env
.venv/bin/python -m scripts.live_guard_smoke
```

The setup configures a development procurement account and rotates its demo API key. The smoke test edits the seeded RFQ and restores its initial product/price on success. Add `--exercise-outage` to test stopping and restarting the development engine. See [guard design, supported edits, and tests](docs/odoo-po-guard.md).

The guarded workflow also runs the live four-link allow and the 12 engine-enforced WBS deny fixtures. The 13th, `oversized`, is enforced at Odoo ingress and is covered by `simulation.tests.live_deny_suite`:

```bash
source .portauth/keys.env
.venv/bin/python -m scripts.live_chain_smoke
```

This checks PortAuth itself, not the full Caldwell/Brenner simulation. Live
simulation acceptance still requires the separate WBS bridge and native
evidence/state providers.

## Progress Check

Done:
- Compose stack: Odoo, 2× Postgres, PortAuth issuer + engine (pinned), OPA. Image digests pinned. Seed, setup and smoke scripts.
- W1.3 baseline ([`BASELINE.md`](BASELINE.md)).
- W1.2 enforced in CI (`python -m scripts.check_pins`).
- W1.5 wired, not yet run: `python -m scripts.live_chain_smoke --fast` in `guard.yml`; `scripts.fast_smoke` is offline only and is not W1.5.
- All 6 WBS 2 cards, offline: profiles, attenuation check, env keys (none in repo), `issue_root`, valid chain, 13 deny fixtures. 91 tests pass.
- WBS 4, ingress in `portauth_odoo` (W4.1–W4.4): the JSON-2 hook is found and written up ([`docs/odoo-json2-hook.md`](docs/odoo-json2-hook.md)); agent writes need valid `X-PortAuth-Chain` and `Idempotency-Key` headers, else 403; protected methods read them with `ingress.current()`; agent group. Odoo tests: `scripts/test_odoo_module.sh`, also run by the smoke test.
- After pulling this branch, re-run `./scripts/setup_environment.sh` to upgrade the dev database and add the agent group (until then every agent counts as a human).
- W5.1–W5.3 and W6.1: shared authorization, two-second Odoo timeout, bounded denial diagnostics, and an agent PO-line model guard. Local validation: 117 Python tests, 39 Odoo tests, and signed-chain live allow/deny/outage checks.
- Optional guarded-demo setup exports actual PO/line/baseline values and serves agent public keys. A GitHub Actions workflow runs Python, Odoo, and live guard tests after push.

Not done:
- WBS 1: vendor receiver (W1.1), full bill/journal/4-agent seed (W1.4), teammate README check (W1.6).
- Live integration (W3.7, W9.4, W10.1, W10.2) is implemented and locally verified with both receivers. See [completion review](docs/cross-company-completion-review.md) and confirm hosted checks before merge.
- Offline fixtures use `P00001`; live issuance binds actual Odoo records. The combined setup, eight live scenarios, all 13 deny fixtures, and two-receiver revocation/outage checks are documented in [simulation setup](simulation/README.md).
- WBS 3, W5.4, W6.2–W6.4, and WBS 7–12.

## Tests

The [two-company simulation](simulation/README.md) supplies Caldwell/Brenner
CSV fixtures, eight scripted scenarios, live terminal/browser progress, and
native-evidence assertions. Validate its data with `python3 -m simulation.validate`
and run its offline contracts with `python3 -m unittest discover -s simulation/tests -t . -v`.
Live execution depends on completed WBS services and the documented seed/evidence bridge.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Unit Tests

- `test_attenuation.py`: `check_attenuation`, a pure function, fed hand-written claim dicts.
- `test_keys.py`: key generate/load/sign through an injected env. Also scans the repo for private keys.
- `test_issue_root.py`: `issue_root` with HTTP stubbed.
- `test_procurement_demo.py`: prototype CLI with PortAuth mocked.
- `test_profiles.py`: root profile and Friday expiry, with a fixed clock. Its delegation tests also call `check_attenuation`, so those count as component tests.

Bugs found and fixed:
- The mirror accepted a widening when the parent's list was `[]`, because Python treats it as false.
- It crashed on malformed constraints.

### `test_malformed_constraint_is_rejected_not_raised`

- **Unit:** `check_attenuation(parent, child)` in [`portauth_chain/attenuation.py`](portauth_chain/attenuation.py). Returns `None` if the child is no wider, else the reason.
- **Outside the test:** signing, keys, the real profiles, chain structure, PortAuth, the clock.
- **Input:** 3 parents with one bad constraint each, child = copy of parent:
  - Numeric with no `operator`
  - Cumulative with `maxAmount: "lots"`
  - StringPattern with no `pattern`

  One `subTest` each.
- **Expected:** a reason containing `malformed`, and no exception.
- **Check:** `assertIsNotNone(reason)` and `assertIn("malformed", reason)`. An exception errors the test.
- **Run:** `.venv/bin/python -m unittest tests.test_attenuation.AttenuationTests.test_malformed_constraint_is_rejected_not_raised -v` → OK (2026-10-15).
- **Control:** the function takes plain dicts, not tokens. Each case is a dict literal, with no keys, network or Docker.
- **Observe:** it returns a reason, not a bool. The test can tell "malformed" from "widened" from accepted, and the reason names the cause (`KeyError: 'operator'`).
- **Failure:** before the fix: `FAILED (errors=3)`, with `KeyError: 'operator'`, `ValueError: could not convert string to float: 'lots'`, `KeyError: 'pattern'`. Fix: catch the error and return `malformed constraint (...)`. This fails closed and is stricter than PortAuth.
- **Next:** send the same credentials to the real engine once agent issuers exist.

## Integration Tests

- `test_chain_integration.py` (4 tests): a chain goes profiles → keys → tokens (sign) → header (transport) → tokens (decode) → attenuation. Each test checks every hop: header size and tokens, per-link signature, decoded = minted, link continuity, per-link reason.
- `test_fixtures.py`: the valid chain and 13 deny fixtures, run through `tests/chain_oracle.py`, an offline copy of PortAuth's check order.
- `scripts/smoke_test_environment.sh`: CLI against the live engine. Needs Docker; not run for this branch.

Bug found and fixed: the delegation builders shallow-copied constraints, so editing a child also edited its parent. Not covered yet: the real engine as receiver.

### `test_child_edits_after_parent_is_signed_do_not_leak_into_parent`

- **Components:**
  - `profiles` builds d1 from the root.
  - `keys` supplies the signers.
  - `tokens` signs both links.
  - `header` encodes and decodes the chain.
  - `tokens` decodes the links.
  - `attenuation` compares child to parent.
- **Interaction:** root signed → coordinator edits d1 → d1 signed → chain sent → checked.
- **Input:** fresh keys through an injected env; fixed `NOW`. One fault: append `V-OTHER` to d1's vendors after the root is signed.
- **Expected:**
  - in-memory root vendors `["V-VENDOR"]` (intermediate)
  - received root `["V-VENDOR"]` (intermediate)
  - received d1 `["V-VENDOR", "V-OTHER"]` (intermediate)
  - `check_attenuation(root, d1)` names `V-OTHER` (final)
- **Check:** `assertEqual` on the 3 lists, then `assertIn("V-OTHER", ...)`.
- **Run:** `.venv/bin/python -m unittest tests.test_chain_integration.ChainIntegrationTests.test_child_edits_after_parent_is_signed_do_not_leak_into_parent -v` → OK (2026-10-15).
- **Risk:** parent and child share dicts. A child edit then silently changes the parent, and the minting side sees nothing wrong.
- **Control:** `load_private_jwk(name, environ)` and builders that take `now`. Throwaway keys, fixed clock, no stack, so the injected edit is the only variable.
- **Observe:** every hop is plain data: dicts, JWT payloads that decode without a key, a base64url JSON header. The test can compare the root in memory, after transport, and next to the child.
- **Failure:** with the shallow copy put back, the test fails at line 114, the first intermediate check: `['V-VENDOR', 'V-OTHER'] != ['V-VENDOR']`. The root changed before signing, so the bug is in `profiles`, not tokens, header or attenuation. Fix: `delegate()` deep-copies.
- **Next:** run the same case against `/evaluate/batch` and expect `delegation_widened` on link 1.

## Ops

```bash
docker compose ps
docker compose logs -f portauth-engine
docker compose stop        # keeps data
docker compose down -v     # deletes DB volumes; rerun setup after
```

Pins live in [`docker-compose.yml`](docker-compose.yml), [`scripts/fetch_portauth.sh`](scripts/fetch_portauth.sh) and [`docker/portauth/source.sha256`](docker/portauth/source.sha256). Credentials are dev-only, and services bind to localhost.

AI tools were used to assist with creating this project and documentation. All AI-generated content was reviewed and validated by the project team.
