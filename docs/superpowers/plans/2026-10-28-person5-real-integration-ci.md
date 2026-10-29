# Person 5 — Real Integration and CI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish W1.2 pin enforcement and the W1.5 verifier smoke, and wire the combined stack and Person 1's bridge configuration. Run the PR #9 runner end-to-end (W3.7/W10.1) and a named live deny suite covering every WBS deny fixture (W10.2), checked against real Odoo, Brenner and engine evidence.

**Architecture:** Continue the existing Person 5 branch. Reuse PR #9's `simulation.run`, `LiveBackend`, role functions, `seed.prepare`, `report.write_report`, the event log and the run-directory layout. Three new modules carry no orchestration of their own: a dependency check and bridge-configuration writer, an independent run verifier and a deny suite. The verifier reads engine-signed audit records and the Odoo bill directly. The deny suite drives the payment wizard through `LiveBackend.rpc` and resolves outcomes through the configured bridge. Until Persons 1–4 merge, the live CI job fails loudly at the dependency check. Offline tests use explicit doubles.

**Tech Stack:** Python 3.10–3.12 stdlib (`unittest`, `urllib`), Bash, Docker Compose v2, GitHub Actions.

**Spec:** `docs/kyndryl-integration-contracts-v1.md` **version 1.1** (verified on `origin/codex/person1-script-roles-bridge` and `origin/feature/w1.4-w6-finance-guards`; identical copies; not yet on `main`), `simulation/INTEGRATION.md`, `simulation/PROVIDERS.md` (Person 1 branch), `docs/task-cards.md` W1.2, W1.5, W3.7, W10.1, W10.2.

## Starting state (verified 2026-10-28)

- PR #9 is merged: `main` = `c1528fa`. The shared foundation is `main`, so no stacked base is needed for runner code.
- `origin/feature/person5-real-integration-ci` (`56103f1`, Sonith Guduru, based on `c1528fa`) already adds `scripts/check_pins.py`, `scripts/fast_smoke.py`, `scripts/live_chain_smoke.py`, their tests, and guard/simulation workflow steps. This plan **builds on that commit** and does not replace it. Three of its defects are fixed below:
  1. `check_pins` globs only `*.Dockerfile` and hard-codes exactly two PortAuth Dockerfiles. W9 adds `docker/brenner/Dockerfile`, which the checker skips, and a third PortAuth build, `docker/brenner/engine.Dockerfile`, which makes the checker fail.
  2. `fast_smoke.py` is offline only. W1.5 says "sends 1 permit and 1 deny fixture **to the verifier**", so the offline smoke does not meet W1.5.
  3. `live_chain_smoke` sends `oversized` straight to the engine, but `chain_too_large` is produced only by Odoo ingress (`custom_addons/portauth_odoo/ingress.py:52`, `tests/chain_oracle.py:29`). The engine never emits it, so that fixture cannot pass at the engine.
- Unmerged dependencies, which the live job needs and offline tests double:

| Owner | Branch | Supplies | State |
|---|---|---|---|
| A / Person 1 | `codex/person1-script-roles-bridge` | `simulation/wbs_bridge.py`, `simulation/PROVIDERS.md` | Unmerged |
| B / Person 2 | `feature/w1.4-w6-finance-guards` (stacked on A) | `simulation.finance_provider`, `scripts/seed_canonical.sh`, `d2_claims(..., bill_id=)`, bill/payment guards | Unmerged |
| C / Person 3 | `feature/w7-evidence-idempotency` | Odoo `portauth.decision.lookup_native`; **no PROVIDERS.md-shaped evidence provider module yet** | Unmerged |
| D / Person 4 | `feature/w9-brenner-receiver` | `brenner` Compose profile, `brenner.setup`; `brenner/integration.py` **does not match the PROVIDERS.md vendor signatures** (no `preflight`/`prepare`, `snapshot(path, binding)`) | Unmerged |

## Global Constraints

- Exit codes: `0` all selected cases pass, `1` scenario/assertion failure, `2` startup/preflight/missing dependency, `130` interrupt.
- No second runner, no `--mode` flag, no four-agent HTTP stack, no authorization simulator. A test-only service double never becomes a runtime fallback.
- Bridge configuration is exactly `PORTAUTH_SIMULATION_BRIDGE=simulation.wbs_bridge` plus `PORTAUTH_SIMULATION_{FINANCE,EVIDENCE,VENDOR}_PROVIDER`. There is no default provider.
- Key convention unchanged: `"sim:" + sha256(f"{namespace}:{receiver}:{logical_action}").hexdigest()[:40]`. Receivers are `Odoo` and `Brenner`. The wizard key is `key + ":wizard"`.
- `PORTAUTH_ODOO_URL` defaults to `http://localhost:8069`, `PORTAUTH_BRENNER_URL` to `http://localhost:3300`, the Odoo engine to `http://localhost:3200` and the Brenner engine (W9 Compose) to `http://localhost:3400`. Transport URLs are not audiences.
- W1.5 sends 1 permit and 1 deny to the live verifier, both checked in **≤ 30 s**.
- W10.2: every deny fixture has a named test, with **≥ 10 green**. The eight scenarios do not substitute.
- Never infer verdicts from HTTP status or expectations. A 400/409/5xx/timeout is a failure, never an expected denial.
- Private bindings and evidence stay owner-only (`0600`). CI uploads only `summary.md` and `results.csv`.
- Images pinned by `@sha256:` digest, Actions by 40-hex commit, PortAuth source by the 40-hex `&portauth-commit` anchor. Never edit `vendor/portauth`.
- Offline tests must run on the existing matrix (ubuntu/windows/macos-15-intel × py3.10/3.12) without Docker or Bash.
- Don't use `continue-on-error`, `skip` or `xfail` to hide missing dependencies.

## Review Focus

1. **Ingress-enforced fixture (`oversized`)**: there is no W7 decision and no engine audit. The suite must prove the ingress refusal *and* the absence of a native decision. It must not wait for evidence or call the absence an outage. Tests: Task 5, `test_ingress_fixture_*`.
2. **Audit record not yet signed or missing**: the verifier re-reads a bounded number of times, then fails. A 404 or `verified:false` is never a pass. Test: Task 4, `test_unsigned_audit_record_is_retried_then_fails`.
3. **Outage during a deny probe** (HTTP 503 or timeout) is reported as an integration error, never counted as a green denial. Test: Task 5, `test_http_503_is_integration_error_not_denial`.
4. **Pin checker on W9's real layout**: no false failure on the third PortAuth Dockerfile, and no false pass on a plain `Dockerfile`. Tests: Task 1, `test_accepts_w9_layout`, `test_rejects_unpinned_base_in_plain_dockerfile`.
5. **Private artifacts leaking through CI uploads**: the upload step may name only `summary.md` and `results.csv`. Test: Task 6, `test_uploads_exclude_private_runtime_files`.

---

### Task 1: Branch setup and W1.2 pin enforcement

**Files:**
- Modify: `scripts/check_pins.py`
- Modify: `tests/test_pin_policy.py`
- Modify: `BASELINE.md` (the "Supporting images … tags, not yet digests — W1.2" row is now false)

**Interfaces:**
- Produces: `check_repository(root: Path = ROOT) -> None` (raises `PinPolicyError`) and `validate_image_reference(reference: str, origin: str) -> None`. Both names are unchanged; the test file keeps importing them.

- [ ] **Step 1: Create the branch on top of the existing Person 5 commit**

```bash
git fetch origin
git switch -c feature/person5-live-acceptance origin/feature/person5-real-integration-ci
git merge-base --is-ancestor c1528fa HEAD && echo "PR #9 present"
```
Expected: `PR #9 present`.

- [ ] **Step 2: Write the failing tests**

Replace the two near-identical temp-repo bodies with one helper, `_write_repo(root, *, compose_images=..., dockerfiles=..., requirements=..., workflow=...)`. The helper writes a minimal valid repository, and each test overrides one piece. Add:

```python
def test_accepts_w9_layout(self):
    # issuer.Dockerfile, engine.Dockerfile, brenner/engine.Dockerfile (all COPY vendor/portauth + ARG),
    # plus brenner/Dockerfile (no vendor/portauth, pinned FROM), compose passes *portauth-commit three times
    check_repository(root)  # no raise

def test_rejects_unpinned_base_in_plain_dockerfile(self):
    # docker/brenner/Dockerfile: "FROM odoo:19.0"
    with self.assertRaisesRegex(PinPolicyError, r"docker[/\\]brenner[/\\]Dockerfile:1"): check_repository(root)

def test_rejects_portauth_dockerfile_without_source_arg(self):
    # a Dockerfile containing "vendor/portauth" but no "ARG PORTAUTH_SOURCE_COMMIT"
    with self.assertRaisesRegex(PinPolicyError, "PORTAUTH_SOURCE_COMMIT"): check_repository(root)

def test_rejects_literal_source_commit_build_arg(self):
    # compose: "PORTAUTH_SOURCE_COMMIT: " + "a" * 40   (literal, not the anchor)
    with self.assertRaisesRegex(PinPolicyError, r"\*portauth-commit"): check_repository(root)

def test_checks_every_compose_file(self):
    # docker-compose.override.yml with "image: redis:7"
    with self.assertRaisesRegex(PinPolicyError, "docker-compose.override.yml"): check_repository(root)

def test_rejects_unpinned_requirement(self):
    # requirements.txt: "PyJWT[crypto]>=2.10"
    with self.assertRaisesRegex(PinPolicyError, "requirements.txt:1"): check_repository(root)
```
Keep `test_current_repository_is_fully_pinned`, `test_rejects_untagged_and_floating_image_references`, `test_rejects_malformed_digest` and `test_rejects_action_ref_not_pinned_to_full_sha`.

- [ ] **Step 3: Run the tests to verify that the new ones fail**

Run: `python -m unittest tests.test_pin_policy -v`
Expected: the five new rejection/acceptance tests FAIL (`test_accepts_w9_layout` fails with "both PortAuth Dockerfiles…"). Existing tests PASS.

- [ ] **Step 4: Implement in `scripts/check_pins.py`**

- Dockerfiles are every file under `docker/` named `Dockerfile` or ending in `.Dockerfile`.
- Compose files are `docker-compose*.yml`, `docker-compose*.yaml`, `compose*.yml` and `compose*.yaml` at the root. Check every `image:` line in each, and raise if no images are found across all of them.
- Each Dockerfile whose text contains `vendor/portauth` must contain `ARG PORTAUTH_SOURCE_COMMIT`, and at least one such Dockerfile must exist. This replaces `!= 2`.
- Every `PORTAUTH_SOURCE_COMMIT:` value in compose files must be `*portauth-commit`, with at least one occurrence. The error message names `*portauth-commit`.
- Every non-blank, non-`#` line in `requirements.txt` must match `^[A-Za-z0-9_.-]+(\[[A-Za-z0-9_,.-]+\])?==[A-Za-z0-9_.+!-]+$`. The error names `requirements.txt:<line>`.
- The `source.sha256` and workflow-action checks are unchanged.

Update the `BASELINE.md` row to say supporting images are digest-pinned and enforced by `scripts/check_pins.py`.

- [ ] **Step 5: Run the tests to verify that they pass**

Run: `python -m unittest tests.test_pin_policy -v && python -m scripts.check_pins`
Expected: all PASS; `PASS: Compose images, Docker bases, PortAuth sources, and workflow actions are pinned.`

- [ ] **Step 6: Run the W9 layout check against the real branch**

```bash
git worktree add ../w9-pin-check origin/feature/w9-brenner-receiver
cp scripts/check_pins.py ../w9-pin-check/scripts/ && (cd ../w9-pin-check && python -m scripts.check_pins); git worktree remove --force ../w9-pin-check
```
Expected: `PASS`. If it fails, the message must name a genuinely unpinned reference. Report it to Person 4 and don't loosen the rule.

- [ ] **Step 7: Commit**

```bash
git add scripts/check_pins.py tests/test_pin_policy.py BASELINE.md
git commit -m "ci(pins): cover plain Dockerfiles, every PortAuth build, compose overlays and requirements (W1.2)"
```

---

### Task 2: W1.5 verifier smoke and engine-level fixture routing

**Files:**
- Modify: `portauth_chain/fixtures.py` (add `INGRESS_ENFORCED` next to `ROOT_MUTATING`)
- Modify: `scripts/live_chain_smoke.py`
- Modify: `tests/test_live_chain_smoke.py`
- Modify: `.github/workflows/guard.yml`

**Interfaces:**
- Produces: `portauth_chain.fixtures.INGRESS_ENFORCED: frozenset[str] = frozenset({"oversized"})`, which Task 5 consumes.
- Produces: `scripts.live_chain_smoke.main(argv) -> int` with a new `--fast` flag, plus `FAST_DENY = "expired"` and `FAST_BUDGET_SECONDS = 30`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_live_chain_smoke.py`, keep `invoke()` and patch `live_chain_smoke.time.monotonic` where needed:

```python
def test_full_mode_sends_every_engine_fixture_but_not_ingress_ones(self):
    engine = [f for f in DENY_FIXTURES if f.name not in INGRESS_ENFORCED]
    # results: 1 allow + len(engine) correct denials
    code, stdout, _, _, evaluate = self.invoke(results)
    self.assertEqual(code, 0)
    self.assertEqual(evaluate.call_count, len(engine) + 1)
    self.assertIn("oversized: enforced at Odoo ingress; covered by simulation.tests.live_deny_suite", stdout)

def test_fast_mode_sends_one_permit_and_one_deny(self):
    # args + ["--fast"]; results: allow, then deny with error "credential_expired"
    self.assertEqual(code, 0); self.assertEqual(evaluate.call_count, 2)
    self.assertIn("W1.5", stdout)

def test_fast_mode_fails_when_over_30_seconds(self):
    # monotonic side_effect=[0.0, 30.5]
    self.assertEqual(code, 1); self.assertIn("30", stderr)

def test_fast_mode_rejects_permit_for_deny_fixture(self):
    # second result allowed=True -> code 1, "unexpected permit" in stderr
```
Update `test_requires_live_allow_then_every_full_deny_fixture` to count engine fixtures only.

- [ ] **Step 2: Run the tests to verify that they fail**

Run: `python -m unittest tests.test_live_chain_smoke -v`
Expected: FAIL. `INGRESS_ENFORCED` cannot be imported and `--fast` is unknown.

- [ ] **Step 3: Implement**

- `fixtures.py`: add `INGRESS_ENFORCED = frozenset({"oversized"})`, with a one-line comment that Odoo ingress, not the engine, enforces the 32 KiB header limit.
- `live_chain_smoke.main`: record `started = time.monotonic()` first. With `--fast`, evaluate the valid chain and then only the fixture named `FAST_DENY`. Otherwise evaluate every fixture not in `INGRESS_ENFORCED`, and print the delegation line for each ingress fixture. The per-fixture checks are unchanged: the fixture must be denied, with an exact `expected_error` and a non-empty `decision_id`. With `--fast`, fail with exit 1 if `time.monotonic() - started > FAST_BUDGET_SECONDS`, and print `PASS: W1.5 live verifier smoke (1 permit, 1 deny) in {elapsed:.2f}s`.

- [ ] **Step 4: Run the tests to verify that they pass**

Run: `python -m unittest tests.test_live_chain_smoke tests.test_fixtures -v`
Expected: PASS.

- [ ] **Step 5: Wire up CI**

In `.github/workflows/guard.yml`, insert a step right after "Configure the guarded-write scenario", named `W1.5 live verifier smoke (1 permit, 1 deny, ≤30 s)`. It runs `source .portauth/keys.env` and then `.venv/bin/python -m scripts.live_chain_smoke --fast`. Rename the existing live step to `Engine-level four-link allow and engine-enforced deny fixtures`. In `.github/workflows/simulation.yml`, keep the existing offline `scripts.fast_smoke` step, but rename it to `Offline fixture contracts (not W1.5)`.

- [ ] **Step 6: Commit**

```bash
git add portauth_chain/fixtures.py scripts/live_chain_smoke.py tests/test_live_chain_smoke.py .github/workflows/guard.yml .github/workflows/simulation.yml
git commit -m "ci(smoke): live 1-permit/1-deny verifier smoke under 30s; route ingress fixture to Odoo (W1.5)"
```

---

### Task 3: Combined stack and bridge configuration (W3.7: zero manual steps)

**Files:**
- Create: `scripts/integration_env.py`
- Create: `scripts/setup_integrated_stack.sh`
- Create: `tests/test_integration_env.py`

**Interfaces:**
- Produces: `class MissingDependency(RuntimeError)` with attributes `owner: str` (`"Person 1"`…`"Person 4"`) and `detail: str`.
- Produces: `check_dependencies(root: Path = ROOT, environ: Mapping[str, str] = os.environ) -> list[MissingDependency]`. It returns every missing item and raises nothing.
- Produces: `resolve_configuration(root: Path, environ: Mapping[str, str]) -> dict[str, str]`, which raises the first `MissingDependency`.
- Produces: `main(argv) -> int`, which supports `--check` (exit 0/2) and `--write PATH` (default `.portauth/integration.env`, exit 0/2).
- Produces the constants `BRIDGE = "simulation.wbs_bridge"` and `KNOWN_PROVIDERS = {"finance": "simulation.finance_provider"}`. Evidence and vendor names are added when Persons 3 and 4 publish their modules; until then those providers come only from `PORTAUTH_SIMULATION_{EVIDENCE,VENDOR}_PROVIDER`.

Dependency checks run in this order. Each item names its owner:

| Check | Owner | How |
|---|---|---|
| `simulation.wbs_bridge` imports and exposes `PROVIDERS` | Person 1 | `importlib.import_module`; reuse its `PROVIDERS` table for the helper names, without copying it |
| `portauth_chain.profiles.d2_claims` accepts `bill_id=` | Person 2 | `inspect.signature(d2_claims).bind({}, now, bill_id="1")` |
| `scripts/seed_canonical.sh` exists | Person 2 | path check |
| The finance, evidence and vendor provider modules import and each exposes the callable helpers listed in `PROVIDERS[owner]` | Persons 2 / 3 / 4 | import by configured name; a missing name says "set PORTAUTH_SIMULATION_<X>_PROVIDER (not yet published by Person N)" |
| Compose defines services `brenner`, `brenner-engine`, `brenner-db` and `brenner-jwks` | Person 4 | regex over `docker-compose.yml` for `^  <name>:` (no Docker needed) |
| `brenner/setup.py` exists | Person 4 | path check |

This module never calls provider `preflight()`. That stays the runner's job.

- [ ] **Step 1: Write the failing tests** (temporary root plus fake modules injected via `sys.modules` patching)

```python
def test_reports_every_missing_owner_at_once(self):        # empty temp repo
    owners = {m.owner for m in check_dependencies(root, {})}
    self.assertEqual(owners, {"Person 1", "Person 2", "Person 3", "Person 4"})

def test_main_check_exits_2_and_names_owner(self):          # stdout/stderr captured
    self.assertEqual(main(["--check"]), 2); self.assertIn("Person 4", stderr)

def test_provider_missing_helper_is_reported(self):          # fake vendor module without vendor_request
    self.assertIn("vendor_request", " ".join(m.detail for m in check_dependencies(root, env)))

def test_complete_configuration_is_written_owner_only(self): # all fakes present
    self.assertEqual(main(["--write", str(path)]), 0)
    text = path.read_text()
    self.assertIn("export PORTAUTH_SIMULATION_BRIDGE='simulation.wbs_bridge'", text)
    self.assertIn("export PORTAUTH_SIMULATION_FINANCE_PROVIDER='simulation.finance_provider'", text)
    if os.name == "posix": self.assertEqual(path.stat().st_mode & 0o777, 0o600)

def test_rejects_unsafe_configuration_values(self):          # PORTAUTH_SIMULATION_VENDOR_PROVIDER="x'; rm -rf /"
    self.assertEqual(main(["--write", str(path)]), 2); self.assertFalse(path.exists())

def test_never_writes_a_test_double_module(self):            # provider name containing ".tests."
    self.assertEqual(main(["--write", str(path)]), 2)
```

- [ ] **Step 2: Run the tests to verify that they fail**

Run: `python -m unittest tests.test_integration_env -v`
Expected: FAIL with `ModuleNotFoundError: scripts.integration_env`.

- [ ] **Step 3: Implement `scripts/integration_env.py`**

`--write` emits `export NAME='value'` lines for these variables:
- `PORTAUTH_SIMULATION_BRIDGE` and the three provider variables.
- `PORTAUTH_ODOO_URL` and `PORTAUTH_BRENNER_URL` (environment value or the default).
- `PORTAUTH_ODOO_DATABASE` (default `portauth_test`).
- `PORTAUTH_ENGINE_URL` (default `http://localhost:3200`) and `PORTAUTH_BRENNER_ENGINE_URL` (default `http://localhost:3400`).
- `PORTAUTH_FINANCE_ADMIN_KEY`, read from `setup_key` in `.portauth/odoo-agents.json`. This is the setup credential for the provider and verifier, never a role key.

Every value must match `[A-Za-z0-9_.:/=+-]+`, and any provider module name containing `.tests.` is refused. Write the file atomically with mode `0600`, using the same idiom as `simulation.events.private_json`.

- [ ] **Step 4: Run the tests to verify that they pass**

Run: `python -m unittest tests.test_integration_env -v`
Expected: PASS.

- [ ] **Step 5: Write `scripts/setup_integrated_stack.sh`** (`set -euo pipefail`; reuses the existing scripts, adds no new services)

Ordered steps:
1. Run `python -m scripts.integration_env --check` (exit 2 stops before anything is built).
2. Run `bash scripts/setup_environment.sh`.
3. Run `bash scripts/setup_guard_demo.sh`.
4. Run `bash scripts/seed_canonical.sh`.
5. Run `docker compose --profile guard-demo --profile brenner up -d --build --wait --wait-timeout 300 brenner-db brenner-jwks brenner-engine brenner`.
6. Run `python -m brenner.setup --source .portauth/jwks --register`, then `docker compose --profile brenner restart brenner-engine` (as `brenner.setup` instructs) and wait for it again.
7. Run `python -m scripts.integration_env --write .portauth/integration.env`.
8. Print `Integrated stack ready. source .portauth/keys.env && source .portauth/integration.env, then python -m simulation.run --suite full`.

Use the same `.venv` detection as `scripts/smoke_test_environment.sh`.

- [ ] **Step 6: Commit**

```bash
git add scripts/integration_env.py scripts/setup_integrated_stack.sh tests/test_integration_env.py
git commit -m "feat(ci): combined stack setup and fail-closed bridge/provider configuration (W3.7)"
```

---

### Task 4: Independent live-run verifier (W10.1 evidence check)

**Files:**
- Create: `scripts/verify_live_run.py`
- Create: `tests/test_verify_live_run.py`

**Interfaces:**
- Consumes this run-directory layout, which the runner already writes: `summary.json`, `events.jsonl` (START events carry `checkpoint`, `receiver`, `idempotency_key`), `private/<id>.json` (binding) and `evidence/<id>.json` (`decisions[]` with `receiver`, `idempotency_key`, `status`, `audit_record_id`, `outcome`).
- Produces: `verify_run(directory: Path, *, environ: Mapping[str, str], opener=None, sleeper=time.sleep) -> list[str]`. It returns failure strings; an empty list means verified.
- Produces: `main(argv) -> int`, taking a positional run directory. It returns 0 when verified, 1 on failures and 2 when the directory or `summary.json` cannot be read.
- HTTP goes through `simulation.clients.http_json` (reused; timeout 10 s).

Checks:
1. `summary.json` has `total > 0` and `passed == total`.
2. For every decision in every `evidence/*.json`, `audit_record_id` is non-empty. `GET {engine}/audit/verify/{id}` must return `verified is True` and `signedFields.decision == {"PERMIT": "allow", "DENY": "deny"}[status]`. `{engine}` is `PORTAUTH_ENGINE_URL` for `Odoo` and `PORTAUTH_BRENNER_ENGINE_URL` for `Brenner`. An `error` of `"Audit record not yet signed"` is re-read up to 5 times, 0.5 s apart, and then fails.
3. For every `private/<id>.json`, map keys to checkpoints from that scenario's START events. Read `POST {PORTAUTH_ODOO_URL}/json/2/account.move/read` with `{"ids": [bill_id], "fields": ["state", "amount_total", "amount_residual"]}`, a Bearer `PORTAUTH_FINANCE_ADMIN_KEY` and `X-Odoo-Database: binding["database"]`.
   - If the `pay` decision's outcome is `committed`: `state == "posted"` and `amount_residual == 0`.
   - Otherwise, if `post` committed: `state == "posted"` and `amount_residual == amount_total`.
   - Otherwise: `state == "draft"`.
   - Compare decimals with `Decimal(str(x))`.
4. Failure strings carry the scenario ID, the receiver and the check name only. They never include bodies, keys or chains.

Brenner state is not read directly. W9 publishes no authenticated state endpoint beyond D's provider, so record that as an open item in the PR.

- [ ] **Step 1: Write the failing tests** (temporary run directory plus a fake `opener` serving canned JSON per URL)

```python
def test_verified_permit_and_paid_bill_pass(self):
    self.assertEqual(verify_run(run, environ=ENV, opener=fake), [])

def test_unsigned_audit_record_is_retried_then_fails(self):   # always {"verified": False, "error": "Audit record not yet signed"}
    failures = verify_run(run, environ=ENV, opener=fake, sleeper=sleeps.append)
    self.assertEqual(len(sleeps), 4); self.assertTrue(any("audit" in f for f in failures))

def test_missing_audit_record_fails(self):                    # 404 {"error": "not_found"}
def test_decision_mismatch_fails(self):                        # evidence PERMIT, signedFields.decision "deny"
def test_empty_audit_record_id_fails(self):
def test_brenner_audit_is_checked_on_brenner_engine(self):    # asserts URL host :3400 requested
def test_committed_payment_requires_zero_residual(self):       # amount_residual 5245.0 -> failure
def test_denied_payment_requires_unchanged_residual(self):     # pay outcome denied, residual 0 -> failure
def test_failed_summary_fails(self):                           # passed 7 of 8
def test_unreadable_directory_exits_2(self):                   # main([str(missing)]) == 2
def test_failures_never_echo_secrets(self):                    # admin key / chain strings absent from output
```

- [ ] **Step 2: Run the tests to verify that they fail**

Run: `python -m unittest tests.test_verify_live_run -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scripts/verify_live_run.py`** as specified above.

- [ ] **Step 4: Run the tests to verify that they pass**

Run: `python -m unittest tests.test_verify_live_run -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/verify_live_run.py tests/test_verify_live_run.py
git commit -m "feat(ci): verify live runs against signed engine audits and actual Odoo bill state (W10.1)"
```

---

### Task 5: Named live deny suite (W10.2)

**Files:**
- Modify: `simulation/run.py`: extract the request builder. No behavior change.
- Modify: `portauth_chain/fixtures.py`: thread an optional `bill_id`. This is an additive keyword that depends on Person 2's `d2_claims(..., bill_id=)`; record it in the PR as coordinated with B.
- Modify: `tests/test_fixtures.py`
- Create: `simulation/tests/live_deny_suite.py`. The name deliberately avoids the `test*.py` pattern, following `test_live_simulation.py`, so offline discovery never runs live code.
- Create: `simulation/tests/test_live_deny_suite.py` (offline doubles only)

**Interfaces:**
- Produces: `simulation.run.scenario_request(data: Dataset, scenario_id: str, namespace: str) -> dict`. It returns the exact nine-field request; `request["offer"]` is the quote with `journal_code` set. `run()` calls it in place of its inline construction.
- Produces: `fixtures.chain_claims(ctx, now, root=None, *, bill_id: str | None = None)`, `build_valid_chain(signers, ctx, now, root_token=None, *, bill_id=None)` and `DenyFixture.build(signers, ctx, now, root_token=None, *, bill_id=None)`. When `bill_id is None`, `d2_claims(d1, now)` is called exactly as before. Otherwise the call is `d2_claims(d1, now, bill_id=bill_id)`.
- Produces in `live_deny_suite`:
  - `deny_key(namespace: str, fixture_name: str) -> str`, which returns `"sim:" + sha256(f"{namespace}:Odoo:deny:{fixture_name}".encode()).hexdigest()[:40]`.
  - `@dataclass LiveDenyContext`, with fields `backend: LiveBackend`, `evidence` (the imported evidence provider module), `task: Task` (the baseline task, whose `actions` hold amend/accept/post), `binding: dict`, `ctx: AuthorizationContext`, `signers: dict`, `directory: Path`, `events: Events`, `actions: list[dict]` and `rows: list[dict]`.
  - `open_context(environ, output: Path, run_id: str) -> LiveDenyContext`.
  - `submit_fixture(context, fixture: DenyFixture) -> None`, which raises `AssertionError` for a wrong verdict and `IntegrationError` for an outage or uncertainty.
  - `class LiveDenyFixtureTests(unittest.TestCase)` with the class attribute `context`.
  - `main(argv) -> int`: 0 when green, 1 on failures, 2 when `open_context` fails.

`open_context` (setup reuses PR #9 pieces only):
1. Run `backend = LiveBackend(environ=environ)` and `metadata = backend.preflight()`.
2. Import the evidence provider from `environ["PORTAUTH_SIMULATION_EVIDENCE_PROVIDER"]`.
3. Run `request = scenario_request(Dataset(), "S01", f"{run_id}-DENY")`.
4. Run `binding = seed.prepare(backend, request, metadata["audiences"])`, then write it with `private_json(directory/"private"/"DENY.json", binding)`.
5. Build `Task(...)` exactly as `run.run` does, then call `coordinator.start`, `procurement.amend`, `procurement.submit` and `accounts_payable.post`. Each must return truthy; otherwise raise `IntegrationError("deny-suite baseline could not reach a posted, unpaid bill")`.
6. Build `ctx = AuthorizationContext(binding["po_ref"], str(binding["line_id"]), float(money(order["original_unit_price"])), order["currency"])` and `signers = {n: load_private_jwk(n, environ) for n in KEY_NAMES}`.

`submit_fixture(context, fixture)`:
1. Set `key = deny_key(...)` and `bill = str(binding["bill_id"])`. Create a wizard through `backend.rpc(binding, "payments", "account.payment.register", "create", <same body as LiveBackend.perform>, build_valid_chain(signers, ctx, now, binding["root"], bill_id=bill), key + ":wizard")`. Anything other than status 200 and a one-int list raises `IntegrationError`.
2. Set `before = checked_snapshot(backend, binding)` and emit START with `checkpoint="pay"`, `receiver="Odoo"` and `idempotency_key=key`.
3. Call `status, body = backend.rpc(..., "action_create_payments", {...}, fixture.build(signers, ctx, now, binding["root"], bill_id=bill), key)`.
4. Map the status:
   - `200`/`201` → `AssertionError("<name>: unexpected permit")`.
   - Anything other than `403` → `IntegrationError("<name>: unexpected HTTP <n>; not a policy denial")`.
5. **Ingress fixtures:** `body["message"]` must start with `"PortAuth ingress:"`, and `context.evidence.resolve_action("pay", binding, key, 403, body)` must return `{}`. A record means a decision was created behind ingress, which is an `AssertionError`. The `payment_decision_count` must stay the same.
6. **Engine fixtures:** `result = backend.bridge.resolve_action("pay", binding, key, 403, body)`. Require `result["status"] == "DENY"`, `result["constraint"] == fixture.expected_error`, a non-empty `result["decision_id"]` and `result["outcome"] == "denied"`. The `payment_decision_count` must equal `before + 1`.
7. Set `after = checked_snapshot(...)`. Every field in `SNAPSHOT_FIELDS - {"payment_decision_count"}` must equal `before`; a change raises `AssertionError("<name>: denial changed business state")`.
8. Append an action row (`checkpoint="pay"`, `receiver`, `idempotency_key`, `status`, `constraint`, `decision_id`, `audit_record_id`, `outcome`) and a report row (`scenario_id="DENY"`, `checkpoint=fixture.name`, the expected/actual status and constraint, `passed`, `failure`, the IDs and `after` counts). Emit a DENY event.

`LiveDenyFixtureTests`:
- 13 explicit methods named `test_deny_<fixture.name>`, one line each: `self.assert_denied("<name>")`. The names are `widen_added_permission`, `widen_raised_amount_cap`, `widen_added_vendor`, `widen_dropped_constraint`, `widen_changed_po`, `widen_changed_original_price`, `expired`, `wrong_audience`, `broken_link`, `bad_signature`, `malformed`, `oversized` and `unsupported_constraint`.
- `test_every_deny_fixture_has_a_named_test` asserts that the `test_deny_*` suffixes equal `{f.name for f in DENY_FIXTURES}`.
- `tearDownClass` writes `evidence/DENY.json` via `backend.export_evidence(binding, context.task.actions + engine_rows)`. That covers the baseline amend/accept/post decisions, which Task 4's bill-state check needs, plus the engine-fixture rows. Ingress rows are left out because they have no native decision. It then calls `report.write_report(directory, rows, [{"scenario_id": "DENY", "passed": all_rows_passed, "detail": …}])`.

`main(argv)`: takes `--output` (default `simulation.run.DEFAULT_OUTPUT`) and `--run-id` (same validation regex as `run.main`). It calls `open_context` inside a `try` that maps any exception to a safe message and exit 2. It sets `LiveDenyFixtureTests.context`, runs the suite with `TextTestRunner(verbosity=2)`, and returns 0 or 1.

- [ ] **Step 1: Write the failing fixture-threading tests** in `tests/test_fixtures.py`

```python
def test_bill_id_is_passed_to_d2_and_kept_by_d3(self):
    # patch fixtures.d2_claims with a contract double that appends the exact billId constraint (Person 2 contract §6)
    claims = chain_claims(ctx, now, bill_id="103")
    d2_mock.assert_called_once_with(ANY, now, bill_id="103")
    self.assertIn({"type": "StringPatternConstraint", "field": "billId", "matchType": "exact", "pattern": "103"},
                  claims[3]["constraints"])

def test_without_bill_id_d2_is_called_as_before(self):
    chain_claims(ctx, now); d2_mock.assert_called_once_with(ANY, now)
```

- [ ] **Step 2: Run them to verify that they fail, then implement the threading and run again**

Run: `python -m unittest tests.test_fixtures -v`
Expected: FAIL (unexpected keyword `bill_id`), then PASS after the change. `tests.test_live_chain_smoke` and `simulation.tests.test_fixtures` still PASS.

- [ ] **Step 3: Extract `scenario_request` and confirm that runner behavior is unchanged**

Run: `python -m unittest discover -s simulation/tests -t . -v`
Expected: PASS. `test_scenarios` exercises `run.run` end-to-end with the existing double.

- [ ] **Step 4: Write the failing offline suite tests** in `simulation/tests/test_live_deny_suite.py`

Build a `LiveDenyContext` by hand:
- `LiveBackend(bridge=fake_bridge, environ=…, opener=fake_opener)`.
- `fake_bridge` is a `SimpleNamespace` with `resolve_action`, `snapshot` and `export_evidence`, deriving answers from the requested key and the canned state, never from fixture expectations.
- `fake_evidence` is a `SimpleNamespace(resolve_action=…)`.
- A temporary `directory` and an `Events` instance.

Fixtures come from `DENY_FIXTURES`, with the `build` output patched to a short token list so no real signing is needed.

```python
def test_engine_fixture_passes_with_expected_reason_and_unchanged_state(self):
def test_wrong_reason_fails(self):                                   # constraint "permission_denied" -> AssertionError
def test_http_200_is_reported_as_unexpected_permit(self):
def test_http_503_is_integration_error_not_denial(self):              # IntegrationError, row not marked passed
def test_denial_that_changes_business_state_fails(self):              # snapshot payment_count 0 -> 1
def test_ingress_fixture_requires_ingress_refusal_and_no_native_decision(self):
def test_ingress_fixture_with_native_decision_fails(self):            # evidence.resolve_action returns a record
def test_ingress_fixture_without_ingress_message_fails(self):         # 403 with guard message instead
def test_every_deny_fixture_has_a_named_test(self):                    # static check of LiveDenyFixtureTests
def test_main_exits_2_when_preflight_fails(self):                      # patch open_context to raise IntegrationError
def test_teardown_writes_report_and_evidence_owner_only(self):
```

- [ ] **Step 5: Run them to verify that they fail**

Run: `python -m unittest simulation.tests.test_live_deny_suite -v`
Expected: FAIL with `ModuleNotFoundError: simulation.tests.live_deny_suite`.

- [ ] **Step 6: Implement `simulation/tests/live_deny_suite.py`** as specified above.

- [ ] **Step 7: Run the full offline suites**

Run: `python -m unittest discover -s simulation/tests -t . -v && python -m unittest discover -s tests -v`
Expected: all PASS. No live code runs, and `live_deny_suite` is not collected.

- [ ] **Step 8: Commit**

```bash
git add simulation/run.py portauth_chain/fixtures.py tests/test_fixtures.py simulation/tests/live_deny_suite.py simulation/tests/test_live_deny_suite.py
git commit -m "test(live): named live deny suite for all 13 WBS deny fixtures at the Odoo payment boundary (W10.2)"
```

---

### Task 6: Integration workflow, docs and PR

**Files:**
- Create: `.github/workflows/integration.yml`
- Create: `tests/test_integration_workflow.py`
- Modify: `README.md` (WBS progress lines), `simulation/README.md` (integrated-stack commands; replace the `your_wbs_package.simulation_bridge` placeholder with `simulation.wbs_bridge` plus the provider variables)

**Interfaces:**
- Consumes: `scripts.integration_env` (Task 3), `scripts/setup_integrated_stack.sh` (Task 3), `scripts.verify_live_run` (Task 4), `simulation.tests.live_deny_suite` (Task 5) and the existing `simulation.run`.

Workflow `PortAuth live integration` runs on `pull_request`, `push: branches: [main]` and `workflow_dispatch`, with `permissions: contents: read`. It has one job, `live-acceptance` (`ubuntu-latest`, `timeout-minutes: 30`), using the same pinned `checkout`/`setup-python` SHAs as `guard.yml`, Python `3.11`, and a `.venv` install. Steps, in order:
1. `Dependency check (fails until Persons 1–4 merge)`: `.venv/bin/python -m scripts.integration_env --check`.
2. `Combined stack`: `bash scripts/setup_integrated_stack.sh`.
3. `W10.1 full-chain allow (S01, root + d1 + d2 + d3 through payment)`: run `source .portauth/keys.env && source .portauth/integration.env && .venv/bin/python -m simulation.run --scenario S01 --run-id ci-allow-${{ github.run_id }}`, then `.venv/bin/python -m scripts.verify_live_run .portauth/simulation/ci-allow-${{ github.run_id }}`.
4. `W10.2 live deny suite`: run `.venv/bin/python -m simulation.tests.live_deny_suite --run-id ci-deny-${{ github.run_id }}`, then verify that directory.
5. `Full simulation S01–S08`: run `.venv/bin/python -m simulation.run --suite full --run-id ci-full-${{ github.run_id }}`, then verify it.
6. `Upload public reports` (`if: always()`): `actions/upload-artifact` pinned to the full commit SHA of a v4 release. Look it up with `gh api repos/actions/upload-artifact/git/ref/tags/v4.6.2 --jq .object.sha` and add `# v4.6.2`. Its `path:` lists only `.portauth/simulation/*/summary.md` and `.portauth/simulation/*/results.csv`. Set `if-no-files-found: ignore` so the dependency-check failure stays the reported error.
7. `Stop the stack` (`if: always()`): `docker compose --profile guard-demo --profile brenner down --volumes`.

- [ ] **Step 1: Write the failing workflow test** (plain-text checks; PyYAML is not a dependency)

```python
WORKFLOW = Path(".github/workflows/integration.yml")

def test_uploads_exclude_private_runtime_files(self):
    paths = re.findall(r"^\s+\.portauth/\S+$", upload_block, re.MULTILINE)
    self.assertTrue(paths)
    for p in paths:
        self.assertRegex(p.strip(), r"^\.portauth/simulation/\*/(summary\.md|results\.csv)$")

def test_no_step_hides_failures(self):
    self.assertNotIn("continue-on-error", text); self.assertNotIn("|| true", text)

def test_runs_each_acceptance_target_and_verifies_it(self):
    for needle in ("scripts.integration_env --check", "simulation.run --scenario S01",
                   "simulation.tests.live_deny_suite", "simulation.run --suite full"):
        self.assertIn(needle, text)
    self.assertEqual(text.count("scripts.verify_live_run"), 3)

def test_pin_policy_covers_new_workflow(self):
    check_repository()
```

- [ ] **Step 2: Run it to verify that it fails, write the workflow, and run it again**

Run: `python -m unittest tests.test_integration_workflow tests.test_pin_policy -v`
Expected: FAIL (missing file), then PASS.

- [ ] **Step 3: Update the docs**

`README.md` progress lines:
- W1.2 enforced in CI.
- W1.5 = `live_chain_smoke --fast` in `guard.yml`.
- W3.7, W10.1 and W10.2 wired in `integration.yml`, pending A/B/C/D merges.
- No live end-to-end completion claimed.

`simulation/README.md`: add `bash scripts/setup_integrated_stack.sh`, the two `source` lines, and the three acceptance commands with their verify calls. State that `scripts.fast_smoke` is offline only and not W1.5.

- [ ] **Step 4: Run every offline check the matrix runs**

```bash
python -m scripts.check_pins && python -m scripts.fast_smoke && python -m simulation.validate \
  && python -m unittest discover -s simulation/tests -t . -v && python -m unittest discover -s tests -v
```
Expected: all PASS. Also run `python -m scripts.integration_env --check` and expect exit 2, naming Persons 1–4. Record that output for the PR.

- [ ] **Step 5: Live run, only if Docker is available locally**

```bash
bash scripts/setup_environment.sh && bash scripts/setup_guard_demo.sh && source .portauth/keys.env \
  && .venv/bin/python -m scripts.live_chain_smoke --fast && .venv/bin/python -m scripts.live_chain_smoke
```
Expected: `PASS: W1.5 live verifier smoke …` and an engine-level pass for 12 fixtures. If Docker is unavailable, say so in the PR. Do not claim a live pass.

- [ ] **Step 6: Commit, push and open the PR (do not merge)**

```bash
git add .github/workflows/integration.yml tests/test_integration_workflow.py README.md simulation/README.md
git commit -m "ci: live integration workflow for W10.1 allow, W10.2 deny suite and full simulation"
git push -u origin feature/person5-live-acceptance
gh pr create --base main --title "Person 5: real integration and CI (W1.2, W1.5, W3.7, W10.1, W10.2)" --body-file <prepared body>
```

The PR body must include these sections:
- **Changes**, per card.
- **Validation**: the exact offline commands and results; the local live result or "not run locally — Docker unavailable"; and the expected `integration.yml` exit 2 at the dependency check.
- **Mocked in offline tests**: the bridge and provider `SimpleNamespace` doubles, the `d2_claims(bill_id=)` contract double, and HTTP openers.
- **Remaining integration dependencies**: Person 1 bridge merge; Person 2 finance provider, guards, seed and `d2_claims` (`bill_id`); Person 3 evidence provider module (missing); Person 4 PROVIDERS-shaped vendor provider (current `brenner/integration.py` signatures differ), plus the W9 Compose merge and `PORTAUTH_TIER1_REVOCATION_FAILURE_MODE: closed` on `brenner-engine`, which BASELINE.md says denies agent-signed links.
- **Coordinated changes**: the additive `fixtures.bill_id` (B) and `run.scenario_request` extraction.
- The statement that **live W10.1/W10.2 acceptance is not complete** until `integration.yml` passes on merged components.

Bind the PR afterwards (`get_status` / `bind_pr`).
