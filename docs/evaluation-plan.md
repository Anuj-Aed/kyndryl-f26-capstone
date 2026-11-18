# Evaluation-plan suite

From the repository root, run:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# Fast component-only evaluation, without running services:
.venv/bin/python -m scripts.evaluate --offline

# Build/configure the existing isolated development stack if needed:
bash scripts/setup_integrated_stack.sh
source .portauth/keys.env
source .portauth/integration.env

# Run the complete evaluation plan:
.venv/bin/python -m scripts.evaluate
```

On Windows, use `.venv\Scripts\python.exe` for Python commands. Run the Bash
setup/source commands in Git Bash, or import the generated environment as
described in [simulation setup](../simulation/README.md). Dependencies and stack
configuration are the same as the existing integration suite; no new packages
or services are needed.

Every run prints a new `.portauth/evaluation/<UTC timestamp-and-id>/summary.md`
path. Open that Markdown file for a short table of evaluation targets, observed
results and PASS, FAIL, BLOCKED or NOT RUN status. `results.json` contains
individual case results and timing samples. Change the parent directory with
`--output PATH`; each run still gets a fresh subdirectory. Source revision and
the presence of working-tree changes are recorded.

| Plan requirement | Measurement and acceptance rule |
| --- | --- |
| 100% pass rate across 20+ functional credential cases | Existing issuance, profiles, wallet/delegation, chain transport and supplier lifecycle tests: 73 named component cases today. Skips, subtest failures, missing imports and class setup/cleanup errors fail the group. |
| Ten complete manufacturer/vendor workflows | Ten fresh S01 runs: create root, delegate, modify the PO, accept vendor order, post bill, pay, send remittance. Each run uses its own immutable namespace, validates persisted state/native receipts, then independently verifies signed audits and bill state. These are ten executions of the successful workflow, rather than ten different business scenarios. |
| 100% rejection of unauthorized, expired or revoked credentials | All 25 engine-level attacks at both engines, root and child revocation at both protected business receivers, and the 14-case Odoo payment-boundary deny suite. Revocation must first pass a positive control. Denial reasons, signed audits and unchanged business state are required; outages never count as security successes. |
| Zero privilege escalations across 20+ adversarial cases | 25 distinct attacks, each checked at both engines (50 evaluations), including permission additions, removed/retargeted constraints, amount/currency/vendor widening, invalid signatures/links, expiration and audience mismatch. All expected denials must be verified, with zero unexpected permits. |
| Two independent organizational environments | Odoo and Brenner retain their existing separate receivers/engines. Require distinct configured engine URLs, two receiver audiences, valid-chain positive controls, all adversarial checks and both revocations at each organization. |
| At least 95% across 100 Odoo–PortAuth–agent integration requests | A fresh S01 seed supplies a live root and registered procurement delegation. Perform 100 protected PO-line writes with distinct request keys. Each request must have a committed native receipt, matching persisted price/product, its own decision and audit ID, a valid signed audit, and matching independently exported evidence. At least 95 must succeed. |
| Average authorization verification under five seconds | Twenty serial live HTTP authorization calls per engine using a registered four-link chain. Measure the complete `authorize()` call with a monotonic timer; exclude fixture setup and subsequent audit retrieval. Require every sample to be a verified permit and average strictly below 5,000 ms for each engine. This measures verifier latency; workflow/state-read timings are separate. |
| At least 99% across 20 simultaneous authorizations | For each engine, release 20 threads through a barrier and send real HTTP authorization requests. Verify all returned signed audit decisions. With 20 requests, the 99% threshold requires 20/20 successes; 19/20 fails. This checks concurrent verification, without issuing concurrent financial writes. |

Credential modification uses a newly signed, narrower delegation. Existing JWTs
remain immutable. The live root/child revocation checks confirm that previously
registered authority stops working at both organizations. Credential issuance
and retrieval use the existing seed/issuer, wallet, registration, transport and
native-evidence interfaces.

The signed-attack matrix extends the boundary fixtures with focused delegation
attacks. The boundary suite includes an explicit wrong-vendor request-constraint
case. The original integration, deny, simulation and Odoo
module tests remain available. Run all Python regressions with:

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s simulation/tests -t . -v
```

`tests/test_evaluation_cases.py` proves all new signed attacks against the offline
oracle, with a valid-chain control. `tests/test_evaluation_runner.py` checks
threshold boundaries, true 20-worker overlap, evidence tampering, unavailable
services, skips/errors, interruption and report generation. Those tests run in
the existing Python CI discovery; they do not claim live stack acceptance.

The runner executes existing code against the configured development stack,
creates isolated orders/bills/payments and revokes only credentials created for
its checks. It keeps existing stack configuration intact and does not stop
services. It never resubmits an uncertain financial action. Inspect the retained
native evidence before retrying a failed workflow.

`summary.md` and `results.json` contain selected results, without JWTs, API keys,
HTTP bodies or exception messages. Restricted `private/` files contain logs,
bindings and native evidence. The default output directory is gitignored. If you
choose another output location, keep the entire private directory out of source
control. Files/directories use owner-only Unix permissions; Windows inherits
the parent directory's ACLs.

Exit codes: **0** = all requested checks passed (**offline mode still leaves the
overall plan INCOMPLETE**); **1** = an assertion, execution or measurement failed;
**2** = live preflight blocked; **130** = interrupted. Any failed check takes
precedence over blocked preflight. Live requirements are never silently skipped
or replaced with simulated measurements. Reports are updated after each stage,
so completed results remain available if a later stage fails or is interrupted.
