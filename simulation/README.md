# Caldwell × Brenner simulation

Deterministic company scripts, eleven CSV fixtures, eight scenarios,
evidence-backed state assertions, and live terminal/browser progress. No LLM
calls. See [DESIGN.md](DESIGN.md) for the approved business design.

## Integration status

The complete live bridge now uses real Finance, Evidence, and Vendor providers.
Roots are issued with both receiver audiences; delegated tokens are explicitly
registered before use. Both engines verify every link and fail closed on
revocation lookup failures. See the [completion review](../docs/cross-company-completion-review.md)
for local evidence and hosted CI limitations.

The runner sends protected writes to the two independent Odoo deployments:
Caldwell through JSON-2 and the supplier through `/order/accept` and
`/remittance` routes in the same shared addon. WBS cards do not define seed, state-read,
export, or vendor payload schemas; [INTEGRATION.md](INTEGRATION.md) specifies
the narrow bridge that maps those completed-WBS interfaces. Without it,
preflight exits with code 2 before creating company records.

## Run

From the repository root, install the existing `requirements.txt` dependencies.
On macOS, use the `python3` commands below. On Windows, use `python` (or your
virtual environment's `.venv\Scripts\python.exe`); module arguments are identical.

```bash
# Validate CSVs without contacting services or changing company data.
python3 -m simulation.validate

# Offline fixture contracts only. This is NOT W1.5: W1.5 is
# `python3 -m scripts.live_chain_smoke --fast` against the live verifier.
python3 -m scripts.fast_smoke

# Enforce reproducible container/source/action references.
python3 -m scripts.check_pins

# Build/configure the real integrated development stack:
bash scripts/setup_integrated_stack.sh
source .portauth/keys.env
source .portauth/integration.env

# Presentation: four scenarios, live browser timeline, readable pacing.
python3 -m simulation.run --suite demo --watch --pace 1

# Full suite, terminal only.
python3 -m simulation.run --suite full

# Focused walkthrough of rejection at both receivers.
python3 -m simulation.run --scenario S02 --watch --pace 2
```

The guarded stack workflow separately exercises the real PortAuth engine with
one complete four-link allow chain and the 12 engine-enforced WBS deny fixtures
(`oversized` is enforced at Odoo ingress and is covered by
`simulation.tests.live_deny_suite`):

```bash
source .portauth/keys.env
python3 -m scripts.live_chain_smoke
```

This engine-level live check does not stand in for the eight live simulation
scenarios. Those require the Person 1 bridge plus real finance, evidence, and
vendor helpers; offline service doubles are contract tests only.

### Interactive step-by-step presentations

Add `--step-by-step` to pause before each setup, delegation, protected action
and evidence check. The browser shows the upcoming stage and a **Run next step**
button; each click releases one stage. This starts the browser timeline
implicitly. Existing simulations still run automatically without the flag.

```bash
python3 -m simulation.run --scenario S01 --step-by-step --port 0
python3 -m simulation.run --suite demo --step-by-step --port 0
python3 -m simulation.run --suite full --step-by-step --port 0
```

PortAuth enforcement and real credential expiration stay active while paused.
See [interactive demo instructions](../docs/interactive-simulation.md) for the
step boundaries, permissions, lifecycle and verification.

### Integrated stack and live acceptance

`.github/workflows/integration.yml` runs the same commands against a clean
Docker stack. All three production provider names are registered in
`scripts/integration_env.py`; missing imports/helpers still fail before setup.
Use fresh run IDs: namespaces are immutable and are never silently reseeded.

```bash
python3 -m scripts.integration_env --check   # provider/import contracts
bash scripts/setup_integrated_stack.sh       # combined Odoo + guard-demo + Brenner stack
source .portauth/keys.env
source .portauth/integration.env             # bridge and provider variables

# W10.1: S01 allow through payment, then verify the run directory.
python3 -m simulation.run --scenario S01 --run-id ci-allow-local
python3 -m scripts.verify_live_run .portauth/simulation/ci-allow-local

# W10.2: named live deny suite for all 13 WBS deny fixtures.
python3 -m simulation.tests.live_deny_suite --run-id ci-deny-local
python3 -m scripts.verify_live_run .portauth/simulation/ci-deny-local

# Full S01-S08 simulation.
python3 -m simulation.run --suite full --run-id ci-full-local
python3 -m scripts.verify_live_run .portauth/simulation/ci-full-local

# Isolated development stack only: briefly stop issuer; restore all test metadata.
python3 -m simulation.tests.live_security_suite
```

`verify_live_run` exits 0 on a verified run, 1 on a failed assertion and 2 on a
preflight or missing-dependency problem. Run directories hold owner-only
evidence; only `summary.md` and `results.csv` are safe to share (CI uploads
just those). `scripts.fast_smoke` stays offline and does not satisfy W1.5.

Windows PowerShell setup, after completing the WBS stack and bridge:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# Import the generated keys.env as data; do not source its Bash syntax.
Get-Content -LiteralPath .portauth/keys.env | ForEach-Object {
    if ($_ -match "^export (PORTAUTH_KEY_[A-Z_]+)='([A-Za-z0-9_-]+)'$") {
        Set-Item -Path "Env:$($Matches[1])" -Value $Matches[2]
    } else {
        throw "Unexpected line in keys.env"
    }
}
$env:PORTAUTH_SIMULATION_BRIDGE = "simulation.wbs_bridge"
$env:PORTAUTH_SIMULATION_FINANCE_PROVIDER = "simulation.finance_provider"
$env:PORTAUTH_SIMULATION_EVIDENCE_PROVIDER = "simulation.evidence_provider"
$env:PORTAUTH_SIMULATION_VENDOR_PROVIDER = "simulation.vendor_provider"
.venv\Scripts\python.exe -m simulation.validate
.venv\Scripts\python.exe -m simulation.run --suite demo --watch --pace 1
```

These commands do not require PowerShell script activation or an execution-policy
change. Alternatively, use Git Bash for the Bash `source` example above. WBS
Docker setup remains separate from this portable Python runner.

`--watch` prints a localhost URL, normally `http://127.0.0.1:8765`. Open it
before the first action. The timeline refreshes every half second and shows
company/role, action, elapsed time, permits/denials, native IDs, and persisted
business counts. Auto-scroll and a denial filter are available. It remains
open after completion until Ctrl+C, preserving the run's exit code. Use
`--port 0` for an available port.

The terminal flushes START before submission, WAIT every two seconds during
slow responses, and PERMIT/DENY on completion. Handoffs and stopped downstream
work are explicit. Colors require a terminal and respect `NO_COLOR`.
`--pace 0..5` adds an optional presentation pause before each action without
changing credentials or clocks. Live service response time is reported
separately from that pause.

Legacy Windows consoles and redirected output may use a limited encoding.
Characters that encoding cannot represent are escaped in console output only;
UTF-8 events, reports, and the browser retain the original Unicode text.

The browser server binds only to localhost and serves only its HTML and public
events. It cannot serve API keys, native evidence exports, or arbitrary files.
Messages render as text rather than executable HTML.

## Scenarios

| Case | Demonstration |
| --- | --- |
| S01 | 4.9% substitution; $5,245 order, bill, payment, and remittance |
| S02 | 7.8% increase independently rejected at Odoo and Brenner |
| S03 | Unknown root issuer rejected at Brenner |
| S04 | Valid journal BNK2 rejected by the payment allowlist |
| S05 | $8,392 order/bill allowed; payment denied above $8,000 |
| S06 | Expired payment leaf denied, with no 30-minute wait |
| S07 | Identical tampered chain rejected at both receivers |
| S08 | Identical payment/key repeated; one decision and one payment |

Demo selects S01–S04; full selects all eight. Expected denials pass only when
their reason, unchanged state, absence of later actions, and native evidence
match the separate `expectations.csv`. Outages, generic errors, absent evidence,
or permits followed by rollback fail. A payment denial leaves the posted bill
unpaid. There is no real bank transaction.

Data in `data/shared`, `data/buyer`, and `data/supplier` uses decimal strings,
stable references, fictional contacts, zero tax/freight, and relative durations.
UTF-8 CSVs with a BOM and Windows CRLF line endings are also supported. Dataset
hashes identify the parsed rows, so BOM/line-ending changes alone keep the hash.
Policy limits match the existing WBS credential profiles. Actors and the seed
bridge never receive the expectations table.

## Reports and recovery

Each run creates `.portauth/simulation/<timestamp-and-random-id>/` with:

- `manifest.json`: fixture hash, selected cases, service versions/audiences.
- `events.jsonl`: public terminal/browser events.
- `results.csv`, `summary.json`, `summary.md`: checkpoint/final assertions.
- `private/<case>.json`: actual record mapping, root, role API keys.
- `evidence/<case>.json`: native decision/attempt/audit export.

On macOS/Linux, directories use mode 700 and files mode 600. Windows inherits
the parent directory's NTFS permissions; Unix mode bits do not set Windows ACLs,
so use a directory under your own user profile for runtime credentials.
The default output is already gitignored. If using `--output` elsewhere, keep it out of source control:
native W8 exports can contain credential chains.

`--run-id` must name an unused namespace and cannot be a Windows device name
such as `CON`, `NUL`, or `COM1`, on any platform. A previous run is never reseeded or
given a fresh price baseline. No shared database volumes or canonical seed
records are deleted. A timeout can have committed: the scenario stops and
retains its key/evidence instead of issuing another financial action.
Reconcile native state before retrying. A payment followed by failed remittance
remains visible as paid/remittance-pending; do not repay to resend notification.

Replay a retained timeline (or observe another active runner):

```bash
python3 -m simulation.watch .portauth/simulation/<run-id> --port 8765
```

Exit codes: 0 = all selected cases passed; 1 = scenario/assertion failure;
2 = fixture/namespace/preflight/startup error; 130 = interrupted run.

## Verification

```bash
python3 -m unittest discover -s simulation/tests -t . -v
python3 -m unittest discover -s tests -v

# Explicit live acceptance after connecting completed WBS services:
python3 -m simulation.tests.test_live_simulation
```

Offline scenario tests use a **test-only** service double that evaluates real
signed test JWTs and derives state without reading expectations. Runtime CLI
never selects it. HTTP tests inspect actual request envelopes with an injected
transport; timeline tests run a real localhost server. They do not claim live
Odoo/Brenner acceptance. The live entry point is explicitly invoked rather
than auto-skipped or presented as an offline success.

Simulation CI runs fixture validation, simulation contracts, and the existing
Python regression suite on Windows, macOS, and Linux with Python 3.10 and 3.12.
The macOS lane uses `macos-15-intel`: GitHub's `macos-latest` ARM pool failed
to allocate a runner for this PR, cancelling a job before tests could start.
Windows file-locking and legacy-console regressions are covered explicitly;
exact Unix permission assertions run only where those permissions exist. The
existing WBS CI remains responsible for Linux Docker full-stack acceptance
and benchmarks; this matrix does not claim Windows/macOS live Docker acceptance.

The fast smoke is intentionally offline and bounded to 30 seconds; it does not
count as live acceptance. The guarded Linux workflow builds the guard-demo
Compose stack, then checks a real PortAuth four-credential allow and the 12
engine-enforced WBS deny fixtures before the Odoo guarded-write checks. Full Caldwell/Brenner
simulation acceptance still requires the completed WBS bridge and native
evidence/state providers described in [INTEGRATION.md](INTEGRATION.md).

### Agent-first offer demo

`python -m simulation.run --offer-driven --scenario S01 --port 0` starts a
browser-controlled walkthrough with the agent running before Brenner's offer.
Both applications check permission before the runner requests either order update.
See [the flow and failure behavior](../docs/offer-driven-simulation.md).

### One-command full local acceptance

From an initialized checkout with both local Odoo instances running:

```bash
bash scripts/test_all.sh
```

This runs the unit/offline contracts, both native addon suites, live full/deny/offer
workflows, audit verification, supplier concurrency/bypasses and revocation/outage
checks. It uses the current stack's actual Compose configuration. Stop interactive
walkthroughs first: native tests briefly restart Caldwell, and security acceptance
briefly stops the issuer. The final banner is `FINAL ACCEPTANCE: PASS` only when
all twelve groups succeed. Private logs and a JSON summary are under
`.portauth/test-runs/`.
