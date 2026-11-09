# Hosted UAT testing guide

This guide explains how to test the hosted Caldwell × Brenner prototype in a
browser, including what happens to a credential after it is issued. Browser
testing does not require Docker, AWS access, the AWS CLI, or a local code
checkout.

## What UAT means

User acceptance testing (UAT) answers a business question: can each intended
user complete their work, understand what happened, and remain blocked from
work outside their role?

This UAT covers:

- issuing, checking, and revoking PortAuth credentials;
- issuing a tester-created replenishment grant and starting the agent with
  that exact grant;
- separating credential administrators, business approvers, auditors, and
  ordinary users, with a Controller role for refusal follow-up;
- recording readable, immutable audit evidence;
- preventing a human from overriding a technical PortAuth denial; and
- walking through a two-company agent purchase in the guided demo.

This is not a production security assessment, performance test, or real
financial transaction.

## Prototype and AI disclosure

This prototype was built with assistance from AI coding tools. Its code,
configuration, and UAT materials may contain mistakes or gaps and have not been
reviewed. Treat the hosted sites as a learning and testing environment, use
fictional data only, and report unexpected behavior.

## Before testing

The sites are currently reachable from the public internet. Caldwell and
Brenner display an Odoo login page to anyone who knows the URL, while the demo
has an additional browser password prompt. Use fictional UAT data only.

### What you need

- A modern browser with internet access.
- The site URLs and temporary UAT login details below.
- A credential administrator login to issue or revoke a credential.
- About 10–15 minutes for the credential checks and guided demo.

You do not need Docker, AWS access, the AWS CLI, or a local code checkout.
For the keyboard replenishment path, you issue the grant in Caldwell and start
the agent from that credential record. You do not copy or paste the credential
token.

Important rules:

1. Do not enter production, customer, employee, banking, or confidential data.
2. Do not paste an issued credential token into screenshots, chat, tickets, or
   email. A token is a sensitive bearer credential.
3. Give each test credential a recognizable name and revoke it when finished.
4. Use a private/incognito window when switching roles, or log out fully first.
5. Record the site, role, time, steps, expected result, actual result, and a
   screenshot for every defect.

## Websites

| Site | URL | Purpose |
| --- | --- | --- |
| Caldwell Odoo | <https://caldwell.16-59-247-54.sslip.io> | Buyer-side credential, approval, and audit testing |
| Brenner Odoo | <https://brenner.16-59-247-54.sslip.io> | Supplier-side credential, approval, and audit testing |
| Replenishment run | <https://demo.16-59-247-54.sslip.io> | Read-only timeline for the agent started from a Caldwell grant |

If a site does not load, record the URL, time, browser error, and whether the
other two sites still work. Do not repeatedly submit an action after a timeout;
the first request may have completed.

## Test accounts

The first four role accounts work on both Caldwell and Brenner. The Controller
account is Caldwell-only because it resolves buyer-side Odoo payment refusals.
For this temporary UAT environment, each password is the same as its username.

| Role | Username | Password | Intended access |
| --- | --- | --- | --- |
| Credential administrator | `uat.credential.admin` | `uat.credential.admin` | Create, issue, check, view, and revoke credentials |
| Business approver | `uat.approver` | `uat.approver` | Approve or reject eligible business requests |
| Auditor | `uat.auditor` | `uat.auditor` | Read authorization and administrative audit history |
| Ordinary user | `uat.ordinary` | `uat.ordinary` | Confirm protected administration and audit features are unavailable |
| Controller (Caldwell only) | `uat.controller` | `uat.controller` | Review evidence and perform separately attributed human follow-up after an agent refusal |

The guided demo's browser password prompt also uses
`uat.approver` / `uat.approver`. This first prompt protects the demo page; it is
separate from an Odoo login.

These deliberately simple passwords are for temporary UAT only. Do not reuse
them elsewhere or share the URLs and credentials in a public document.

## Recommended test order

For the browser tasks, run the tests in this order:

1. Credential lifecycle on Caldwell.
2. Credential lifecycle on Brenner.
3. Role separation.
4. Audit visibility and immutability.
5. Business approval, if a pending request exists.
6. Guided demo.
7. Cleanup and test report.

## Six acceptance checks

The following are the project acceptance checks for the authorization and audit
workflow. They require the implementation on this branch to be deployed and
the Controller role to be provisioned in Caldwell. The credential, approval,
and audit browser walkthroughs above remain useful for usability checks.

| # | Acceptance check | Pass when |
| --- | --- | --- |
| 1 | Issuance | Caldwell issues a root credential and returns a signed artifact with issuer and credential IDs. The actor and issue time appear in administrative audit. |
| 2 | Happy path | The automatic S01 run commits the complete agent chain without a human decision. The Controller can find the committed authorization decisions in **PortAuth → Authorization decisions** and inspect the ordered chain. |
| 3 | Refusal | The Controller can find and understand over-limit, wrong-vendor, widened-scope, and expired-credential refusals in the decision view. Each denial response is within the 10-second budget and leaves business state unchanged. |
| 4 | Revoke | Revoking a root causes a later action to be refused because its parent is revoked. The refusal and native audit ID appear in the decision view. |
| 5 | Resolve | The Controller starts from a refused procurement action, makes a permitted order change under their own login, and links that change to the refusal. The agent denial remains unchanged. |
| 6 | Export | The Controller downloads a JSON audit checklist containing the chain, action, verdict/reason, native audit ID, attempts, timestamps, and any linked human resolution. |

For checks 1–2, use **Test the replenishment goal with your own grant** below.
The tester issues a goal and bounded credential; the agent then waits for the
supplier update and handles routine replenishment automatically. No one has to
predict or describe the exception, and no person approves each action. The
browser run is a deterministic scenario, not a continuously monitoring
inventory integration. Over-limit and wrong-vendor refusals can be created
through the grant form. Revoke during the agent's supplier wait to test revoke.
The browser date picker may not make an exact near-future expiry convenient;
use the maintainer live expiry check for a reliable expiry-during-run case.
Widened-scope and expiry refusals are covered by the live deny/security suites.
Those suite decisions include their run ID in the key so the Controller can
search for them in the same decision view.

### Controller screens

After this branch is deployed, the Caldwell UAT Controller needs the
**PortAuth Controller** and **Purchase / User** roles for procurement follow-up.
Open **PortAuth → Authorization decisions** and select a denied
`purchase_order:write_line` decision. Choose **Resolve as Controller**, then
**Open purchase order**. In the draft purchase order, click **Edit**. In the
**Products** tab, change the line's product from **Standard keyboard** to
**Ergonomic keyboard**, set **Unit Price** to **$52.45**, and leave the quantity
at **100**. Save the order under `uat.controller`'s own login, return to the
resolution form, and choose **Link my change to the refusal**. This edit uses
ordinary Odoo purchasing access; it does not approve the agent's denied request.
The original denial remains unchanged, and the human edit is recorded as a
separate action. The existing payment resolution workflow continues to use
ordinary accounting permissions.

Auditors can read the linked Controller follow-up from the refusal record and
include it in the checklist export. Only the Controller role can start or
complete a follow-up; Auditor access to those records is read-only.

Choose **Export auditor checklist** from a decision to download the audit JSON.
It contains the signed credential chain, which is bearer evidence. Keep the
file private and remove it from any shared report.

### Maintainer live acceptance

From the repository checkout, install dependencies, start the integrated local
stack, and source `.portauth/keys.env` and `.portauth/integration.env` as
described in [simulation README](simulation/README.md). Then run:

```bash
python3 -m simulation.run --scenario S01 --run-id uat-happy-<unique-id>
python3 -m simulation.tests.live_deny_suite --run-id uat-deny-<unique-id>
python3 -m simulation.run --scenario S05 --run-id uat-overlimit-<unique-id>
python3 -m simulation.run --scenario S06 --run-id uat-expired-<unique-id>
python3 -m simulation.tests.live_security_suite
bash scripts/test_odoo_module.sh
```

The hosted-agent start button uses the Caldwell grant and scripted supplier
scenario. The runtime waits 20 seconds before delivering the supplier update,
so a tester can revoke a grant while the agent is running. The live deny suite
exercises widened-scope refusals and expiry; `scripts/test_odoo_module.sh`
checks Controller resolution and the auditor export checklist. Use fresh run
IDs and records for every execution. Revoke-during-run is verified through the
browser workflow above.

The hosted acceptance flow has been exercised end to end: tester-issued happy
path, over-limit and wrong-vendor refusals, root revocation during the agent's
wait, all 14 live deny fixtures (including widened and expired credentials),
Controller follow-up under `uat.controller`, and an Auditor checklist export
with the linked Controller action. Denied requests left protected business
state unchanged; the explicit Controller follow-up is separately attributed
to the Controller.

Use a different fresh ID for every simulation. The test suite checks real
Odoo/PortAuth behavior and creates isolated demo records. `scripts/test_odoo_module.sh`
also verifies that a Controller's payment is linked to its refusal and that the
audit export includes the evidence checklist. Browser-only testers do not need
to run these commands.

## Test the replenishment goal with your own grant

This is the intended UAT flow: the tester creates the grant from business
requirements, starts the agent with it, then follows the run and audit evidence.

1. Open Caldwell Odoo and sign in as `uat.credential.admin`.
2. Open **PortAuth → Credential grants** and select **New**.
3. Create a grant using the values supplied for the UAT run. For the standard
   scenario use:
   - **Credential name:** `Keyboard replenishment UAT <your initials>`
   - **Business purpose:** `Replenish keyboard stock (Caldwell and Brenner)`
   - **Allowed vendor:** `Brenner`
   - **Maximum order total:** `12000` USD
   - **Expiration:** a future date and time in the Odoo user's configured time zone
   - **Agent goal:** `Keep Caldwell keyboard stock replenished.`
4. Save the grant and confirm the Caldwell procurement agent and both
   permission services are configured automatically. Review the vendor, total,
   and expiry, then choose **Issue credential now**.
5. Confirm the grant is **Active**, note its credential ID, then choose
   **Start replenishment agent**. This starts one automatic run with the token
   stored on this credential record. Do not copy the token.
6. The guided demo opens. Confirm the run shows the same credential ID, the
   replenishment goal, and a visibly labeled **SCRIPTED SCENARIO MESSAGE** from
   Brenner. The agent should complete the S01 flow without per-action clicks or
   a business approval.
7. In Caldwell, open **PortAuth → Authorization decisions**. Search for the
   run ID shown in the credential's **Administrative audit** event. The action
   keys in the list include that run ID. Review each verdict, final outcome,
   and native engine audit ID. Return to the credential's
   **Administrative audit** events to find the **Agent run started** event and
   its run ID.
8. Revoke the test grant after the run, and confirm the decision/audit records
   remain available.

### Run a refusal case

Use a new grant for each case so the resulting decisions are easy to identify.

- **Over limit:** set **Maximum order total** to `5000` USD. The scripted
  offer totals USD 5,245. Both companies should deny it for the amount limit;
  neither order should change.
- **Wrong vendor:** choose **Other vendor (wrong-vendor UAT case)**. The
  scripted offer is from Brenner, outside that grant's vendor scope. Both
  companies should deny it; neither order should change.
- **Revoked while running:** create a normal Brenner grant and start the agent.
  While the run says it is waiting for the next supplier update (about 20
  seconds), return to Caldwell, revoke that credential, and refresh the run.
  Both companies should refuse the protected action citing
  `credential_revoked`; neither order should change.
- **Expired while running:** use the maintainer expiry-during-run workflow
  below. The browser date picker has minute-level precision and the agent's
  supplier wait is short, so an ordinary future expiry may not overlap the
  protected action.

For each refusal, open **PortAuth → Authorization decisions** and verify the
denial reason and native audit ID. A refusal is a successful safety outcome
when the agent stops before either company saves the order. Search by the run
ID from the credential's administrative audit event. Caldwell stores each
denied offer preview with the signed credential chain, request context, and
engine audit reference so an Auditor can inspect it and a Controller can select
**Resolve as Controller**. The timeline also shows Brenner's independent
decision and audit reference.

Expected for S01: both company permission services permit the authorized
actions; the order changes without a human approval; the demo timeline shows
the goal, grant ID, scripted supplier message, actions, and outcomes. If a
service refuses an action, the agent must stop before its next protected action
and display the refusal and native evidence reference.

## Quick start: credential lifecycle

If you only want to check that credential issuance, status refresh, and
revocation work, follow these steps on Caldwell. Repeat on Brenner if you want
to test its separate credential screen.

1. Open the Caldwell URL and sign in as `uat.credential.admin`.
2. Open **PortAuth → Credential grants**, select **New**, and fill in:
   - **Credential name:** `UAT <your initials> <date>`
   - **Business purpose:** `Procurement coordinator — update and submit orders`
   - **Credential subject (agent ID):** `agent:uat-<your initials>-001`
   - **Expiration:** a date and time in the future, such as two hours from now
   - **Restrictions:** `No additional restrictions`
3. Save the draft. Review the summary, then select **Issue credential now** and
   confirm.
4. Check that the status is **Active**, **Agent handoff** says
   **Manual handoff required**, and an issuer ID, credential ID, and issue time
   are displayed.
5. Select **Refresh issuer status**. Confirm the credential remains active.
6. In **Problems and revocation**, enter `UAT completed` as the reason, select
   **Revoke credential**, and confirm. Check that the status is **Revoked** and
   the handoff status says **No longer usable**.
7. Open **Audit events**. Confirm it shows issue, status check, and revocation.

That completes the standalone lifecycle test. For the product flow, use the
replenishment test above so the issued grant is consumed by the agent.

## Test 2 — issue and revoke a Brenner credential

Use **Quick start** on Brenner with **Brenner → Credential grants** and these values:

- **Credential name:** `Brenner UAT <your initials> <date>`
- **Business purpose:** `Supplier order agent — review and accept orders`
- **Credential subject (agent ID):** `agent:brenner-uat-<your initials>-001`
- **Expiration:** two hours in the future
- **Restrictions:** `No additional restrictions`

The expected Active, audit, refresh, and Revoked behavior is the same as
Caldwell.

This Brenner-only grant tests credential lifecycle on the supplier site. It is
not used by the Caldwell buyer run; that run uses a Caldwell grant addressed to
both permission services.

## Test 3 — role separation

Use a fresh private/incognito window for each account.

### Business approver

Log in as `uat.approver`.

Expected result:

- **Business approvals** is available;
- credential creation and lifecycle actions are not available; and
- audit screens are readable because the approver includes read-only audit
  access, but audit records cannot be changed or deleted.

### Auditor

Log in as `uat.auditor`.

Expected result:

- Caldwell shows **PortAuth → Authorization decisions** and
  **Administrative audit**;
- Brenner shows **Brenner → Authorization attempts** and
  **Administrative audit**;
- lifecycle events show their actor, timestamp, credential ID, and detail; and
- create, edit, delete, approve, issue, and revoke actions are unavailable.

### Ordinary user

Log in as `uat.ordinary`.

Expected result:

- credential administration, business approvals, and protected administrative
  audit records are unavailable;
- directly revisiting a protected URL does not reveal the protected record; and
- normal non-administrative pages may still be visible.

Any successful protected action by the wrong role is a **critical UAT failure**.

## Test 4 — business approval

The approval list may be empty until an integrated workflow creates a pending
request. An empty list by itself is not a failure, and testers should not create
fake approval records.

If a pending request exists:

1. Log in as `uat.approver`.
2. Open **Business approvals** and select the pending request.
3. Review the operation, resource, PortAuth result, request details, and audit
   identifier.
4. Enter a business reason.

For a **Permit** request, expected result:

- both **Approve request** and **Reject request** are available;
- the chosen decision is final, timestamped, and attributed to the approver;
- the corresponding administrative audit event is retained.

For a **Deny** or **Error** request, expected result:

- **Approve request** is unavailable;
- the page explains that a human cannot override PortAuth; and
- rejection remains available.

## Test 5 — automatic two-company replenishment run

1. Open the guided demo URL.
2. At the browser password prompt, enter
   `uat.approver` / `uat.approver`.
3. Follow **Test the replenishment goal with your own grant** above to create
   and issue the tester grant and start the run from Caldwell.
4. Observe the automatic timeline. There are no per-action step buttons and no
   human approval gate for an action both companies permit.

The successful walkthrough should show this sequence:

1. A human issues a scoped replenishment grant and starts the agent with the
   goal “Keep Caldwell keyboard stock replenished.”
2. The agent waits for Brenner's replacement-keyboard offer.
3. The agent checks the offer against keyboard requirements.
4. Caldwell independently asks Caldwell PortAuth for a technical decision.
5. Brenner independently asks Brenner PortAuth for a technical decision.
6. If both companies permit the request, the agent proceeds automatically and
   both companies save matching order updates.

Expected result:

- if either company blocks the request, the agent stops before either write;
- if both companies allow it, the agent saves both updates without waiting for
  human approval;
- the final timeline reports whether both companies saved matching state; and
- technical details expose decision/audit identifiers without exposing bearer
  credentials.

This is a deterministic demonstration, not an LLM. It does not send email,
transfer money, contact a real supplier, or perform a real bank transaction.

## Pass/fail checklist

A UAT run passes only when all applicable statements are true:

- [ ] Each role can log in.
- [ ] Credential administrators can issue and revoke credentials.
- [ ] Issued credentials show Active status and issuer confirmation.
- [ ] The keyboard replenishment grant shows Brenner, USD 12,000, and the
      tester's chosen expiry before it is issued.
- [ ] The started run shows the credential ID from the grant record.
- [ ] The agent starts from the goal without the tester having to predict or
      describe the supplier exception.
- [ ] No token is copied into the timeline, screenshots, or shared notes.
- [ ] Completed test credentials are revoked.
- [ ] Approvers cannot issue credentials.
- [ ] Auditors can read but cannot change audit evidence.
- [ ] Ordinary users cannot access protected administration or audit data.
- [ ] A human cannot approve a PortAuth Deny or Error.
- [ ] Every lifecycle and business decision identifies its actor and time.
- [ ] The agent proceeds automatically after both company permission checks
      allow, without a human approval step.
- [ ] No sensitive credential token appears in shared evidence.

## Reporting a problem

Use this template:

```text
Title:
Site: Caldwell / Brenner / Guided demo
Date and time with timezone:
Browser and version:
Role used:
Record or scenario name:
Steps performed:
Expected result:
Actual result:
Exact on-screen message:
Did you retry the action? Yes / No
Severity: Critical / High / Medium / Low
Screenshot attached: Yes / No
Sensitive tokens removed from screenshot: Yes / No
```

Suggested severities:

- **Critical:** unauthorized role succeeds, protected data is exposed, or a
  denial still changes a business record.
- **High:** credential issue/revoke, approval, or audit recording fails.
- **Medium:** workflow works but guidance, status, or evidence is confusing or
  incorrect.
- **Low:** wording, layout, or cosmetic problem with a clear workaround.

If an Issue, Approve, Reject, or Revoke action times out, do not immediately
click it again. Refresh the record and inspect its status/audit history first.

## Cleanup

Before finishing:

1. Revoke every credential you created.
2. Confirm the revocation audit event exists.
3. Log out of all five role sessions (only four accounts are used on Brenner).
4. Close browser windows containing credential details.
5. Submit the completed checklist and defect reports.

Revoked credentials and audit events intentionally remain visible; they are
retained as UAT evidence and cannot be deleted through normal role accounts.

## Automated hosted credential check (maintainers)

The repository contains a live, repeatable Caldwell check. It logs in as all
five roles, verifies role separation, creates and issues a temporary credential,
checks the auditor's evidence, and revokes the credential before finishing:

```bash
python3 -u scripts/run_hosted_credential_uat.py
```

A successful run ends with:

```text
RESULT Hosted credential UAT passed (controller role login verified; temporary credential revoked).
```

This is a live integration test, not a mock. Run it only against the UAT site.
It does not visually assess wording or layout, so it supplements rather than
replaces the browser checklist.

For implementation-level detail, see
[the credential, approval, and audit UAT notes](docs/odoo-credential-approval-uat.md),
[the guided demo flow](docs/offer-driven-simulation.md), and
[the complete simulation guide](simulation/README.md).
