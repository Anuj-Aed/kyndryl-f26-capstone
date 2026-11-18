# UAT procedure

Use fictional data only. The hosted prototype was built with assistance from AI
coding tools and may contain mistakes; report unexpected behavior.

## 1. Open Caldwell and sign in

Go to [Caldwell Odoo](https://caldwell.16-59-247-54.sslip.io).

Sign in as the Credential administrator:

- **Username:** `uat.credential.admin`
- **Password:** `uat.credential.admin`

## 2. Create and issue your grant

In Caldwell, open **PortAuth → Credential grants**, then select **New**. Use
the blank form to enter these values for the standard test. Selecting the
business purpose configures the technical agent and receiving systems.

- **Credential name:** `Keyboard replenishment UAT <your initials>`
- **Business purpose:** Replenish keyboard stock (Caldwell and Brenner)
- **Allowed vendor:** Brenner
- **Maximum per order:** 6000 USD
- **Maximum across this credential:** 12000 USD
- **Expiration:** choose a future date and time
- **Agent goal:** Keep Caldwell keyboard stock replenished.

The selected purpose fills in the technical agent, receiving system,
permissions, and standard restriction setting. Leave those generated values
unchanged. Save the grant, review its scope, then choose **Issue credential
now**. Confirm that the grant is **Active**. Keep the credential token private;
you do not need to copy it.

Each order must be no more than the per-order maximum. The cumulative maximum
is shared by every order authorized with that credential over its lifetime.
For example, with the values above, two $5,245 orders are allowed ($10,490
combined), but a third would exceed $12,000. Any single order over $6,000 is
denied even when cumulative budget remains. Issue a new grant when a new
independent cumulative budget is intended.

## 3. Start the agent

From that credential record, select **Start replenishment agent**. This starts a
run using the grant you just issued.

Open the [replenishment run](https://demo.16-59-247-54.sslip.io) when it appears.
The run page opens without a separate login.

Watch for the agent's goal and credential ID, then a clearly labeled scripted
message from Brenner. With the standard grant, the agent should handle the offer
automatically. No person should approve the purchase. Both companies should
check permission and save their matching order updates.

## 4. Check the audit trail

In Caldwell, open **PortAuth → Authorization decisions**. Find the run using the
run ID shown in the grant's **Administrative audit** event for **Agent run
started**. Check the decisions, outcomes, action keys, and native audit IDs.

## 5. Try a refusal

Create and issue a new grant in Caldwell for each refusal test:

- **Over limit:** Set the maximum order total to `5000 USD`. The offer totals
  `5245 USD`. Both companies should deny the change, and neither order should
  update.
- **Wrong vendor:** Choose **Other vendor (wrong-vendor UAT case)**. The offer
  is from Brenner, outside the grant's vendor scope. Both companies should deny
  it, with no order updates.

For each case, find the run in **Authorization decisions** and review the
refusal reason. A refusal means the agent stopped before making the protected
change.

## 6. Try revocation during a run

Create and issue a normal Caldwell grant with **Brenner** as the allowed vendor,
then start the agent. While its timeline says it is waiting for Brenner's next
update (about 20 seconds), return to the grant in Caldwell and revoke it. Refresh
the run. The protected actions should be refused because the credential was
revoked, and neither order should change.

## 7. Try Controller follow-up

Sign in to Caldwell as the Controller:

- **Username:** `uat.controller`
- **Password:** `uat.controller`

In **PortAuth → Authorization decisions**, open a denied procurement decision
and choose **Resolve as Controller**. Make the permitted order change under the
Controller login, then select **Link my change to the refusal**. The original
agent refusal should remain intact, and the human follow-up should appear as a
separate, linked action.

## 8. Export the audit checklist

From a decision, choose **Export auditor checklist**. Check that the downloaded
JSON includes the action, verdict and reason, credential chain, native audit
reference, and any linked Controller action. Keep the export private because it
contains credential-chain evidence.

For each test, note the steps, expected and actual results, time, and any
screenshot or error. Revoke test grants when you finish.
