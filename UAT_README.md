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
- understanding how an issued credential is stored and manually handed to an
  agent;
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
For a basic credential lifecycle test, you do not need to connect a real agent
or copy the credential token.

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
| Guided demo | <https://demo.16-59-247-54.sslip.io> | Browser-controlled Caldwell × Brenner purchase walkthrough |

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
| Controller (Caldwell only) | `uat.controller` | `uat.controller` | Review evidence and perform a separately attributed human payment after an agent refusal |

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
| 5 | Resolve | The Controller starts from a refused payment, performs the payment through ordinary Odoo accounting under their own login, and links the actual reconciled payment to the refusal. The agent denial remains unchanged. |
| 6 | Export | The Controller downloads a JSON audit checklist containing the chain, action, verdict/reason, native audit ID, attempts, timestamps, and any linked human resolution. |

These checks are distinct from the **guided demo** below. The guided demo pauses
so a presenter can follow each stage. When both PortAuth services permit the
replacement, the agent saves it automatically without a business approval. The
step controls only advance the walkthrough; they do not grant permission.

### Controller screens

After this branch is deployed, assign the Caldwell user both **PortAuth
Controller** and **Accounting / Billing** access. Open **PortAuth →
Authorization decisions** to review agent actions and the ordered signed chain.
On a denied payment decision, choose **Resolve as Controller**. The resolution
opens its vendor bill; select Odoo's normal **Register Payment** action and
complete the payment as the Controller. Return to **PortAuth → Controller
resolutions**, select the created reconciled payment, then choose **Complete
and link payment**. This records human follow-up; it does not rewrite the
agent's denial.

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

Use a different fresh ID for every simulation. The test suite checks real
Odoo/PortAuth behavior and creates isolated demo records. `scripts/test_odoo_module.sh`
also verifies that a Controller's payment is linked to its refusal and that the
audit export includes the evidence checklist. Browser-only testers do not need
to run these commands.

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

That completes the lifecycle test. You can stop here; token handoff is a
separate, manual integration step described next.

## Test 1 — issue and revoke a Caldwell credential

Use this longer checklist if you need to record detailed expected results or
test the page messages as well as the credential lifecycle. It covers the same
actions as **Quick start** above.

1. Open Caldwell and log in as `uat.credential.admin`.
2. Open **PortAuth → Credential grants**.
3. Select **New**.
4. Enter these example values:
   - **Credential name:** `UAT <your initials> <date>`
   - **Business purpose:** `Procurement coordinator — update and submit orders`
   - **Credential subject (agent ID):** `agent:uat-<your initials>-001`
   - **Expiration:** two hours in the future
   - **Restrictions:** `No additional restrictions`
5. Save the record.
6. Review the blue **Next action** message, then select
   **Issue credential now** and confirm.

Expected result:

- the status becomes **Active**;
- **Agent handoff** says **Manual handoff required**;
- an issuer ID, credential ID, and issue time appear;
- the **Agent handoff — manual** tab appears and clearly says that Odoo has not
  delivered the token;
- the **Audit events** button shows one issuance event; and
- no error is displayed.

### Where does the issued credential go?

Issuing means PortAuth created and signed a credential, and Caldwell Odoo stored
the bearer token in this grant record. It does **not** mean that the agent
received it. **Credential subject (agent ID)** is the identity written into the
credential; it is not an email address, mailbox, or wallet destination.

The current UAT project has no automatic agent-wallet connection. To use this
grant with a separately configured agent, an operator must:

1. Open **Agent handoff — manual** while signed in as a credential administrator.
2. Copy the token into the intended agent's credential wallet or secure
   configuration. Do not put it in source code, a README, screenshots, chat, or
   tickets.
3. Configure the agent client to load the token into the credential chain it
   presents to the receiving system. The client sends the encoded chain with a
   protected request; the receiving system checks the credential before acting.
4. Keep the agent's application/API login separate. The PortAuth credential is
   not an Odoo username, password, or API key.

These steps apply only if a compatible agent wallet/client has already been
configured. The hosted UAT sites do not provide a wallet-import screen or a
**Test with agent** button. The guided demo creates its own credentials and does
not use a grant issued from **Credential grants**. For the basic lifecycle test,
leave the token in Odoo; refresh issuer status and revoke the grant below.

7. Select **Refresh issuer status**.

Expected result: the credential remains **Active**, and another audit event is
recorded.

8. Open **Problems and revocation**, enter `UAT completed` as the revocation
   reason, select **Revoke credential**, and confirm.

Expected result:

- the status becomes **Revoked**;
- **Agent handoff** changes to **No longer usable**;
- the page explains that the credential cannot be restored;
- issue and revoke actions are no longer available; and
- the audit history contains issuance, status-check, and revocation events with
  the acting user and timestamps.

## Test 2 — issue and revoke a Brenner credential

Repeat Test 1 on Brenner using **Brenner → Credential grants** and these values:

- **Credential name:** `Brenner UAT <your initials> <date>`
- **Business purpose:** `Supplier order agent — review and accept orders`
- **Credential subject (agent ID):** `agent:brenner-uat-<your initials>-001`
- **Expiration:** two hours in the future
- **Restrictions:** `No additional restrictions`

The expected Active, audit, refresh, and Revoked behavior is the same as
Caldwell.

The same manual handoff rules apply on Brenner. Issuing stores the token in
Brenner Odoo; it does not deliver it to the named agent. The current guided demo
does not consume this manually issued credential.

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

## Test 5 — guided two-company demo

1. Open the guided demo URL.
2. At the browser password prompt, enter
   `uat.approver` / `uat.approver`.
3. Read the **Your turn** panel before each action.
4. Select **Run next step** to advance exactly one stage.
5. Run the two company permission checks. If both permit, the agent proceeds to
   update both orders automatically. If either denies, the agent stops and the
   orders remain unchanged. There is no business approval prompt.

The successful walkthrough should show this sequence:

1. A human starts a purchase agent with limited authority.
2. The agent waits for Brenner's replacement-keyboard offer.
3. The agent checks that the offer is within its own scope.
4. The agent prepares a conditional acceptance without saving either order.
5. Caldwell independently asks Caldwell PortAuth for a technical decision.
6. Brenner independently asks Brenner PortAuth for a technical decision.
7. If both checks permit the request, the agent proceeds automatically.
8. Both companies recheck authority and save their matching order updates.

Expected result:

- each click advances the walkthrough but does not approve or authorize an
  action;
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
- [ ] Active credentials clearly show **Manual handoff required**.
- [ ] Testers understand that issuing stores the token in Odoo but does not
      deliver it to an agent.
- [ ] Testers understand that the guided demo uses its own credentials, not a
      manually issued grant.
- [ ] Completed test credentials are revoked.
- [ ] Approvers cannot issue credentials.
- [ ] Auditors can read but cannot change audit evidence.
- [ ] Ordinary users cannot access protected administration or audit data.
- [ ] A human cannot approve a PortAuth Deny or Error.
- [ ] Every lifecycle and business decision identifies its actor and time.
- [ ] The guided demo clearly shows that both company permission checks are
      required and the agent proceeds automatically after both allow.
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
