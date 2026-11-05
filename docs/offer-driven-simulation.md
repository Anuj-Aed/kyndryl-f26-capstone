# Offer-driven simulation

This is a separate browser-controlled mode. The existing automatic and
step-by-step purchase/bill/payment simulations stay available.

```bash
source .portauth/keys.env
source .portauth/integration.env
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070
python -m simulation.run --offer-driven --scenario S01 --port 0
```

Open the printed browser URL. Only **Run next step** advances the walkthrough.
The company applications must run this branch's updated code: Caldwell exposes
`purchase.order.line.check_offer`; Brenner exposes `/order/check`. Restart the
local applications after updating their mounted source. The checks perform no
order writes and grant no reusable write authorization.

## Flow

1. **Human starts the agent.** Create isolated demo records and issue the signed
   permission for this purchase. The running purchase agent can change the
   purchase and submit a supplier order. Its permission retains the original
   purchase/vendor/currency/expiry restrictions, a $12,000 total limit, and a 5%
   price-increase ceiling. It cannot post bills or make payments in this mode.
2. **Agent waits; Brenner publishes an offer.** The agent is already alive before
   the offer is delivered. Brenner says next week's keyboard order is unavailable
   and proposes replacements. A JSON mailbox transports the scripted message.
3. **Agent reads and checks its scope.** Check keyboard requirements, purchase
   operations, exact price arithmetic, spending limit and permission times. An
   out-of-scope offer is declined and neither company is asked to update an order.
   This local check is a preliminary check, not an authorization decision.
4. **Agent prepares conditional acceptance.** Write an acceptance to its outbox,
   pending the two company checks. It is not a confirmed supplier order.
5. **Caldwell Odoo asks Caldwell PortAuth.** Derive context from Caldwell's real
   order and proposed edit, then evaluate the actual portable credential chain.
   Leave the purchase unchanged.
6. **Brenner Odoo asks Brenner PortAuth.** Send the conditional acceptance with
   the same chain. Brenner derives its own context from its supplier records and
   uses its separate engine. Leave its order unconfirmed. If either company
   refuses, do not request either business update.
7. **Human approves or rejects after both allow.** The business approver sees
   the proposed replacement only after both technical checks permit it. A
   rejection leaves both orders unchanged. A technical denial never reaches
   this approval step, so a person cannot override PortAuth.
8. **Save both orders after human approval.** Use the existing protected purchase
   write and supplier acceptance paths. Each receiver rechecks permissions and
   revocation at save time; previews cannot bypass those checks. Verify both
   saved orders and their native decisions, and independently verify the signed
   audits for the preliminary checks.

The agent is a script in a long-lived demo process. It waits for the presenter to
publish the offer rather than being started by the offer. This walkthrough covers
one offer for one purchase. Its current credentials are bound to that purchase;
it does not grant unrestricted authority over future weekly purchases, consume
an external email inbox, run an LLM, or automatically create more offers. Start a
fresh run to demonstrate a different purchase. No bill is posted and no payment
is made in this mode.

## Separate databases and failure handling

“Both permit, then human approval, before saving” is enforced by the runner: a
refusal, unavailable permission check, or human rejection leaves both business
records unchanged. Preview audits/attempts and the human decision event are
retained. A preview is advisory, not a permission reservation.

The two order saves are separate transactions, not an atomic distributed
transaction. Permission can expire or be revoked between a preview and a save,
and a service can fail. If one save succeeds and the other fails, the walkthrough
reports `needs_attention`, never success. It does not silently undo a committed
purchase, retry with a new identity, or claim both records rolled back. Guaranteed
all-or-nothing database updates would require a separate coordination/recovery
protocol in both applications.

## Demo variants and evidence

- `S01`: agent accepts within scope; both companies check, then save the order.
- `S02`: 7.8% price increase; the agent declines before requesting company changes.
- `S03`: unfamiliar credential issuer; company checks reject the request.
- `S07`: altered proof of permission; company checks reject the request.

Unknown-issuer and tampering variants are explicit negative fixtures in the
walkthrough, not ways to create real authority. The existing billing/payment
variants remain in the original runner; `--suite full` is not combined with
`--offer-driven`.

The run folder contains `offer-result.json`, `summary.json`, `results.csv`, the
public timeline, and private bindings, mailbox messages and evidence. Raw
credentials stay in the private files. `offer-result.json` records workflow state,
preliminary decisions/audit IDs and actual attempted writes. The existing live
run verifier can independently check a completed S01's write evidence:

```bash
python -m scripts.verify_live_run .portauth/simulation/<run-id>
```
