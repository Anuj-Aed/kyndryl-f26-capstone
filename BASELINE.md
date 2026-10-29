# PortAuth baseline

Recorded 2026-10-15 against the source, not a running stack.

## Pinned version

| Item | Value |
| --- | --- |
| Repository | <https://github.com/kyndryl-open-source/aiagent-portable-authorization> |
| Commit | `53328ce3a28e958316da378c9d97dbccdb974234` (2026-06-28) |
| Issuer / engine | Built from source by `portauth-docker-compose.yml`; no published images to pin by digest |
| Supporting images | `postgres:16-alpine`, `openpolicyagent/opa:1.0.0`, pinned by `@sha256:` digest in Compose and enforced by `scripts/check_pins.py` (W1.2) |

Check out exactly this commit before running the quickstart:

```bash
git -C ../aiagent-portable-authorization checkout 53328ce3a28e958316da378c9d97dbccdb974234
```

## Capabilities we depend on

| Capability | Answer | Evidence and consequence |
| --- | --- | --- |
| **Decision signing** | **Yes** | Every evaluation writes a signed audit record (`GET /audit/records/:id`, `GET /audit/verify/:id`, key at `/audit/signing-key`). The `/evaluate` HTTP response itself is not signed; it returns `auditRecordId`, and the signed record is the evidence. |
| **Multi-audience** | **No** at issuance | The issuer's request schema takes `audience` as a single string. The engine's verifier does accept an `aud` array and allows if any entry matches `PORTAUTH_EVALUATOR_ID`. A two-receiver root (W9.4) needs a token signed outside `/credentials/issue`. |
| **Revocation** | **Yes** (Tier 1) | `POST /credentials/revoke` plus introspection at `<iss>/credentials/introspect`. A credential the issuer never stored introspects as `active: false` and is treated as **revoked**. Introspection that cannot be reached is ignored under the default `PORTAUTH_TIER1_REVOCATION_FAILURE_MODE=open`. |

## Other findings that shape WBS 2 and later

- **No custom claims.** `/credentials/issue` rejects unknown fields (`additionalProperties: false`) and the engine's normalised payload drops them. The signed `authorizationContext` is therefore carried as typed exact-match constraints (see `portauth_chain/profiles.py`).
- **Delegation links are agent-signed.** For `/evaluate/batch` each child must have `iss` equal to its parent's `sub` and `delegatedFrom` equal to its parent's `jti`. Every link is verified as a credential in its own right, so each agent ID must be registered at the engine as a trusted Tier 1 issuer with a `jwksUri` the engine can reach.
- **Agent issuer setup (added 2026-10-27).** `scripts/setup_guard_demo.sh` starts the optional `guard-demo` public JWKS service and registers the four agent IDs for the root operations. Without that setup the engine still fails delegated link 1 with `signature_invalid` (JWKS fetch fails). See `docs/odoo-po-guard.md` for the live guarded-write setup; the fixed deny-fixture suite remains primarily offline.
- **Agent-signed links and revocation.** An agent ID such as `agent:buyer-procurement` yields an unreachable introspection URL, which passes under the default fail-open mode. Setting the mode to `closed` would deny every delegated chain.
- **Attenuation does not compare expiry.** `verifyAttenuation` checks permissions and constraints only. A child whose `exp` outlives its parent is not rejected as widened; it fails only once the parent expires. Our profiles cap child expiry at the parent's.
- **Clock skew.** The engine checks `nbf` with no tolerance. `issue_root` lets the issuer stamp `nbf` itself, and agent-signed links backdate `nbf` by 60 s.
- **Every constraint applies to every action.** Constraints are conjunctive and a missing context field denies (`context_field_missing`). Each protected method must send every field any constraint in the leaf names.
- **Issuer signing key lives in the issuer database** (`portauth_signing_keys`), generated on first use. To make the live issuer sign as the buyer with our key, the key is inserted there (`python -m portauth_chain.keys issuer-sql`).
- **Default identities in PortAuth's compose:** issuer `http://portauth-issuer:3100`, engine audience `http://portauth-engine:3200`, admin keys `dev-issuer-key-change-me` / `dev-engine-key-change-me`, database `portauth` as `postgres`.
