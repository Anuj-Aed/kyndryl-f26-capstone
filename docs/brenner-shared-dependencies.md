# W9 shared-interface handoff (proposals only; not implemented)

> Historical review/handoff. Its remaining W9.4/Vendor blockers have since been
> implemented and tested. The current design is [shared-chain lifecycle](shared-chain-lifecycle.md);
> current acceptance evidence is [completion review](cross-company-completion-review.md).
> Statements below describe the earlier component-review state.


W9 must not change teammate-owned issuance, registration, revocation, Odoo,
simulation, or client implementations. The Brenner receiver uses the existing
`portauth_chain.authorization.authorize()` unchanged. This document identifies
the remaining W9.4 dependencies for coordination; it is not approval to implement them.

## Multi-audience registered root — credential/PortAuth issuer owner

Current pinned source:

- `vendor/portauth/portauth-issuer/src/schemas/issue-request.json`: `audience` is
  a single string. Proposed backward-compatible change: accept a nonempty string
  OR a nonempty array of distinct nonempty audience strings.
- `vendor/portauth/portauth-issuer/src/services/credentialIssuer.js`: signing
  already sets the supplied audience as `aud`. Ensure an array is persisted
  unambiguously in the `portauth_issued_credentials.audience` TEXT column
  (`vendor/portauth/portauth-db/migrations/001-issuer-tables.sql`), or design a
  backward-compatible migration. Do not rely on a driver's PostgreSQL-array
  string coercion as an undocumented contract.
- `portauth_chain/issue_root.py`: expose an optional audience-list argument,
  retaining the current single-audience default and Friday expiry/context rules.
- Add owner-managed schema/service/client tests. If modifying pinned source,
  use tracked, reviewed build extensions and source-integrity tests, not a dirty
  ignored `vendor/` checkout or relaxed hash verification. The owner must choose
  the tracked extension paths and any manifest update.

Required output: an issuer-signed, persisted root with
`aud=["http://portauth-engine:3200", "http://brenner-engine:3200"]`, issued for
the actual simulation PO/line/original-price/currency context. Children keep the
same audience array. Existing string-audience callers must continue to work.
Re-signing an issued JWT with edited claims or merely adding a local fixture to
a wallet does not meet this contract. Issuer introspection must recognize its ID.

## Registered delegated links — wallet/registration and revocation owners

Agent-signed links use `agent:buyer-coordinator`, `agent:buyer-procurement`, and
`agent:buyer-ap` as `iss`. The current engine appends `/credentials/introspect`
to these non-HTTP identities. In fail-open mode this is silently unavailable;
Brenner explicitly uses fail-closed mode, so those chains are denied.

Files requiring an owner-reviewed design:

- `vendor/portauth/portauth-engine/src/services/credentialVerifier.js`:
  `lookupTrustedIssuerMetadata()` currently reads only `jwks_uri`; introspection
  must resolve from trusted administrator-controlled issuer configuration.
  Existing `metadata` on trusted-issuer records could carry a documented endpoint,
  or an owner can choose a schema migration. Do not accept client-provided
  introspection URLs at Brenner's business endpoints.
- `vendor/portauth/portauth-engine/src/services/revocationClient.js`: retain
  strict unavailable/unknown/revoked semantics; tests must cover malformed
  introspection responses as well as outages. The current client treats any
  successful JSON response without explicit false/revoked as active; a robust
  registry contract must return authoritative booleans, never a generic 200.
- `portauth_chain/delegator.py` / `wallet.py`, or a new owner-managed lifecycle
  adapter: define how every newly minted child becomes introspectable before
  use, how registration proves the approved signer/issuer, and how revocation
  is persisted. Avoid silently changing `mint_child()`'s local/offline contract.
- The shared issuer/registration service needs an authenticated, validated
  registration contract for agent-signed credentials, if it is chosen as the
  authority. No such API is introduced by W9. A caller must not be able to
  self-register arbitrary credentials as active under another issuer.

No `skipRevocationCheck`, `revocation_mechanism=none`, fail-open override, or
synthetic always-active introspection service is acceptable as a workaround.
Adding a shared `introspectionUrl` override to `authorize()` is not implemented.

## Person 1 simulation owner

`simulation/INTEGRATION.md`'s bridge remains owned by Person 1. Use the supplied
`brenner.integration` helpers for the supplier half, then compose them with
real Caldwell setup/snapshot/decision/export functions. Register an observed
payment only after native Odoo state proves it committed; supplier helpers must
not predict a payment from an authorization permit or supplier order total.

Still absent: Odoo bill/payment guards, complete role/account seeding, native
Odoo attempt/decision/export models, and the complete production bridge. W9
does not advertise these capabilities or supply a fake replacement.

## Transport/client owner

Business routes retain `X-PortAuth-Chain` and `Idempotency-Key`. There is no new
Authorization header, shared secret, caller-selected verifier, presenter, or
introspection URL. These are bearer-credential semantics, not new proof of
possession. Each route fixes its required presenter identity and operation;
PortAuth checks subject binding and all credential authority.

The isolated engine's evaluation endpoint is loopback-published on 3400 for
development diagnostics; direct evaluation grants no access to the order store.
Public deployment, TLS/mTLS, authenticated presenter transport, or protected
engine-evaluation tokens require a separate client-owner agreement. The current
shared authorize function cannot send an engine bearer token without an extension.

## Required eventual acceptance evidence

Run with unchanged registered root+d1 bytes at Caldwell PO write and Brenner
order acceptance, then unchanged full-chain bytes at payment/remittance. Record
both independent engine audit IDs and persisted business outcomes. Repeat with
wrong audience, revoked root/child, introspection outage, widened scope, tampered
payload, and expired leaf. Until this is executed successfully, W9.4 is partial.
