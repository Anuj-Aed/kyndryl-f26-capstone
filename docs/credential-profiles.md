# Credential profiles: root and d1–d3

The buyer chain has four credentials. The PortAuth issuer signs the root for the Coordinator. Each agent then signs a narrower child for the next agent. The code lives in [`portauth_chain/profiles.py`](../portauth_chain/profiles.py). A decoded root is in [`examples/root-credential.json`](../examples/root-credential.json).

```
Buyer issuer ──root──▶ Coordinator ──d1──▶ Procurement ──d2──▶ Accounts Payable ──d3──▶ Payments
```

PortAuth keeps only its own claims (see [BASELINE.md](../BASELINE.md)). The signed **authorization context** is therefore made of four exact-match constraints under `authorizationContext.*`. PortAuth's attenuation rule stops any delegate from changing them, and the engine checks them against every request.

## Root — Buyer issuer → Coordinator

| Claim | Value |
| --- | --- |
| `iss` | `http://portauth-issuer:3100` (the PortAuth issuer, signing with the buyer key) |
| `sub` | `agent:buyer-coordinator` |
| `aud` | `http://portauth-engine:3200` (the buyer verifier) |
| `exp` | The next Friday at 17:00 America/Chicago. If issued on a Friday at or after 17:00, the Friday after that. |
| `permissions` | `purchase_order:write_line`, `vendor_bill:post`, `vendor_payment:register`, `vendor_order:submit`, `vendor_remittance:send` |

| Constraint type | Field | Value | Purpose |
| --- | --- | --- | --- |
| `EnumeratedListConstraint` | `vendorRef` | allowed `["V-VENDOR"]` | Approved vendors |
| `NumericLimitConstraint` | `amount` | `lte 12000` USD | $12,000 cap on any single action |
| `StringPatternConstraint` | `authorizationContext.poId` | exact PO ID | Binds the chain to one PO |
| `StringPatternConstraint` | `authorizationContext.lineId` | exact line ID | Binds it to one PO line |
| `NumericLimitConstraint` | `authorizationContext.originalPrice` | `eq` original unit price, USD | Signed base for every price-change check |
| `EnumeratedListConstraint` | `authorizationContext.currency` | allowed `[currency]` | Signed currency |

## d1 — Coordinator → Procurement

- **Permissions:** same as the root.
- **Constraints:** the root's six, plus `NumericLimitConstraint priceIncreasePct lte 5`. A 4.9 % substitute is permitted and a 7.8 % one is denied.
- **Expiry:** the root's.

## d2 — Procurement → Accounts Payable

- **Permissions:** `vendor_bill:post`, `vendor_payment:register`, `vendor_remittance:send`. The right to change the PO is removed.
- **Constraints:** d1's seven, unchanged. When minted for one bill (`d2_claims(d1, now, bill_id="103")`), it adds `StringPatternConstraint billId` exact to that bill id, a positive decimal string. Without `bill_id` there is no binding.
- **Expiry:** d1's.

## d3 — Accounts Payable → Payments

- **Permissions:** `vendor_payment:register`, `vendor_remittance:send`.
- **Constraints:** d2's constraints, including its exact `billId` when present, with `amount` tightened to `lte 8000`. Adds `EnumeratedListConstraint journalCode` allowed `["BNK1"]`.
- **Expiry:** 30 minutes from minting, and never later than d2's expiry.

Each child has `iss` equal to its parent's `sub`, `delegatedFrom` equal to its parent's `jti`, and the same `aud`. [`check_attenuation`](../portauth_chain/attenuation.py) repeats PortAuth's "no wider than parent" rule and also rejects a child that outlives its parent. `tests/test_profiles.py` runs it on every link.

Agents can load a chain and their signing key with the [`Wallet`](../portauth_chain/wallet.py), then mint and append a narrower child with the [`Delegator`](../portauth_chain/delegator.py). See [Agent wallet and delegator](agent-wallet.md) for the API and its trust boundary.

## Context fields each protected action must send

PortAuth applies every constraint in the leaf credential to every action, and treats a missing field as a deny. `request_context()` builds the common part.

| Action | Leaf | Fields |
| --- | --- | --- |
| `purchase_order:write_line` | d1 | `vendorRef`, `amount` (projected PO total), `priceIncreasePct`, `authorizationContext.{poId, lineId, originalPrice, currency}` |
| `vendor_bill:post` | d2 | the same, with `amount` set to the bill total, plus `billId` |
| `vendor_payment:register` | d3 | the same, plus `billId` and `journalCode`, with `amount` set to the payment amount |
