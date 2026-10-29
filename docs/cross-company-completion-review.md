# Cross-company integration completion review

Reviewed October 29, 2026. This supersedes the remaining-blocker sections of the
[earlier PR #10–#14 review](integration-review-pr10-14.md).

## Outcome and scope

The W9.4 shared-chain and production Vendor composition blockers are implemented.
The real simulation now completes S01–S08 against Odoo and Brenner, with actual
business-state reads and independently verified signed engine audits. Hosted CI
is a separate merge gate; no GitHub merge is claimed by this document.

The integration branch preserves the five component PRs and merges the teammate
`feature/person5-live-acceptance` implementation at `71a10fb`. Remaining fixes are
published on PR #14 so its checks exercise the complete tree before the component
PRs merge. Intended order: #10, #11, #12, #13, #14.

## Implemented shared work

- Real persisted multi-audience roots, preserving single-audience compatibility.
- Explicit authenticated registration of script-signed delegation chains, exact
  JWT hash binding, immutable IDs, persistent revocation, and ancestor/root checks.
- Trusted introspection metadata, strict malformed/unavailable handling, required
  Caldwell roots, and unknown-issuer rejection before network key discovery.
- Production Vendor adapter, authenticated supplier setup/state/evidence APIs,
  actual issuer public-key snapshots, and container-owned persisted supplier state.
- Administrator-only observed Odoo payment reads that require full reconciliation,
  a committed native payment decision, and its atomic business receipt.
- Real payment-to-remittance binding; no IDs or commits inferred from a permit.
- Clean-stack live CI for S01, S01–S08, all 13 denial fixtures, and actual
  revocation/introspection failures at both receivers.

The detailed service and lifecycle contract is
[shared-chain lifecycle](shared-chain-lifecycle.md).

## Review findings fixed during completion

1. Teammate live acceptance was not yet on the aggregate CI branch. Its verifier,
   named denial suite, setup and workflow now run with the actual component code.
2. The production Vendor provider and issuer lifecycle were missing. Implemented
   the narrow APIs above without changing the wallet's offline mint contract.
3. The supplier image failed while trying to uninstall Debian's cryptography
   package. Pinned Python dependencies now install in their own target directory.
4. Supplier host-directory permissions depended on the host UID. Its state now
   uses an Odoo-owned image directory backed by a named volume.
5. Brenner originally pinned an offline fixture root key. Setup now snapshots the
   actual live issuer's public JWKS and supplies its real key ID to the receiver.
6. Successful generic introspection JSON could be treated as active. Explicit
   authoritative booleans are now required, with closed failure mode at both engines.
7. Registry infrastructure failures were initially reported as invalid fixtures.
   Invalid cryptographic registrations return 400; infrastructure failures return
   503 and cannot be swallowed by the negative-fixture registration helper.
8. Registration could collide with a real issued root ID. Such IDs are refused;
   different JWT bytes cannot overwrite an existing delegated ID or un-revoke it.
9. Odoo replaced `constraint_unknown` with the attacker-supplied field name. Native
   evidence now retains the engine category; the actual `geo` fixture proves it.
10. Report evaluation rejected the final `replayed` attempt of a committed payment.
    It now requires a preceding committed attempt and retains one logical outcome.
11. Existing guarded-write smoke tokens were not registered. They now follow the
    explicit lifecycle, including unique IDs for changed presenter fixtures.
12. Registration transport followed redirects and read unbounded responses. It
    now refuses redirects, bounds responses, and requires explicit registration.
13. Vendor preflight did not require the configured root issuer or registration
    hook. Both are now part of readiness, before any company records are created.
14. Live verifier HTTP test mocks patched an obsolete import; workflow tests still
    assumed unpublished providers and exactly three live steps. Updated the seams
    and kept masking/cleanup checks for every step that loads setup credentials.

## Local validation

An isolated Compose project `kyndryl-cross-company-completion` used its own
PostgreSQL and supplier volumes; the original workspace checkout was untouched.

- Python host suite: **272 tests passed**.
- Simulation offline suite: **151 tests passed**.
- Real Odoo 19 addon suite on a throwaway database copy: **132 tests passed**.
- Pin policy, 31-test bounded fixture smoke, source SHA-256 verification during
  all three PortAuth builds, and Compose configuration passed.
- Real chain smoke: four-link permit, all engine-enforced denial cases, and fast
  permit/deny acceptance passed. Oversized headers are checked at Odoo ingress.
- Real guarded PO writes: permitted substitution, price/scope/vendor/currency/
  presenter/expiry/signature denials, actual verifier outage/recovery and final
  restoration passed.
- Full S01–S08: **8/8 passed**. S01 persisted one $5,245 order, posted bill,
  reconciled payment and remittance. S08 retained one payment and one logical
  decision with unchanged IDs and committed/replayed attempts.
- Live payment-boundary denial suite: **13/13 fixture cases passed**, with one
  additional coverage test. All denied actions left business state unchanged.
- Two-receiver security suite: **7/7 groups passed**: unregistered child, revoked
  root, revoked child/ancestor propagation, malformed introspection, unreachable
  introspection, actual issuer outage, and registration authentication/continuity/
  signature/immutable-token checks. Each refusal's engine audit independently
  verified; service state and trust metadata were restored.
- Independent run verification reread signed engine audits and actual Odoo bill
  state for full and denial runs. The runner's own PASS output was not sufficient.

Public summaries are produced under `.portauth/simulation/<run-id>/`; private
bindings/credentials/native evidence remain ignored and owner-readable. The
workflow uploads only summary Markdown and results CSVs.

## Limits and merge gate

Local Docker had a content-lease error resolving an already cached pinned Odoo
base for the supplier build. Its receiver image was built with a temporary local
tag of that same cached immutable base; the tracked digest was retained. All
three Node images used tracked Dockerfiles and verified upstream sources. Fresh
Linux hosted builds must still validate the tracked supplier FROM resolution.

The hosted-check connector returned GitHub HTTP 404 for this private repository,
including when selecting account `sowmithb`. This is not a passing or failing CI
result. Obtain actual hosted check results on PR #14's final revision before
merging; do not bypass required checks or reviews. This report does not claim a
passing Windows/macOS Actions matrix or a production deployment.

## Hosted CI follow-up

The user reported six of eight checks passing: both Linux Docker jobs
(`live-acceptance` and `guarded-write`) failed early. Hosted log retrieval still
returns 404, so their exact failing commands have not yet been confirmed.

Review found a reproducible clean-checkout setup defect: the new issuer bind mount
can cause Docker to create `.portauth/jwks` and its parent as root before
`setup_guard_demo.sh` writes its private scenario/key files. Setup now creates
the directories as the invoking user before the first service start, with a
private parent and a public-only JWKS directory. The clean-start regression
fails against the old script and passes with the fix; all 273 host tests pass.
This fixes a confirmed startup issue, but is not a claim that the two hosted
failures have cleared. Inspect their logs or the new hosted run before merging.

### Brenner JWKS clean-start correction

A subsequent hosted run reached Brenner trust setup and failed at
`args.output.chmod(0o755)` with `PermissionError` for
`.portauth/brenner/jwks`. The initial clean-start fix covered Caldwell's public
key mount but missed this separate supplier bind source. The integrated setup
now creates it as the invoking user before either supplier consumer starts.
The parent is private; the public JWKS directory remains 0755 and snapshots 0644.

The new startup-order regression fails against the previous script and passes
as an unprivileged user in a Linux container. Actual `brenner.setup` against the
live issuer also succeeds in a fresh user-owned directory and writes four
public-only snapshots. All 274 host tests pass. All four generated Compose bind
mounts were inspected: they reference just the two directories now prepared
before their first consumers. Hosted success remains to be confirmed on this
new revision; this correction does not weaken permissions or use root setup.
