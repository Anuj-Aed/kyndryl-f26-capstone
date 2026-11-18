# Odoo credential, approval, and audit UAT

The Caldwell and Brenner addons expose three separate human roles. Assign them
from **Settings → Users & Companies → Users** before testing:

- **PortAuth Credential Administrator** creates, issues, checks, and revokes
  grants. Only this role can reveal the issued bearer credential.
- **PortAuth Business Approver** approves or rejects a pending business request.
- **PortAuth Auditor** has read-only access to authorization and administrative
  history. Ordinary internal users cannot read the protected audit records.
- **PortAuth Controller** can review the same evidence and start a human payment
  follow-up after an agent denial. For the payment UAT, also give this user
  Odoo's **Accounting / Billing** access so they can use the normal Register
  Payment flow. Controllers cannot edit an agent decision or turn a denial into
  an approval.

System administrators retain access for installation and recovery.

## Credential UAT

In either Odoo, open **PortAuth/Brenner → Credential grants**. Create a draft
using the guided form: give it a recognizable name, choose a plain-language
business purpose, identify the receiving agent, and set a future expiry. Leave
**Restrictions** at **No additional restrictions** for the basic UAT. The form
derives the receiving system and technical permissions from the selected
business purpose. Only **Advanced — define custom authority** requires an
administrator to enter `operation:action` permissions or JSON constraints.

Select **Issue credential**. The issuer identifier, credential identifier,
issue time, and active issuer state must appear. **Agent handoff** must say
**Manual handoff required**. Issuance stores the bearer value in Odoo; it does
not send it to the agent ID, because that ID is the credential subject rather
than a delivery address. This project currently has no agent-wallet import
endpoint. A custom agent operator must place the bearer value in the intended
agent's wallet or secret configuration, and that agent needs a separate
application/API login. The guided demo issues its own credentials and does not
consume these manually administered grants. The bearer value remains restricted
to credential administrators.

Select **Check issuer status**, then enter a reason and select **Revoke**. The
record must become revoked and remain undeletable. A failed issue enters
**Needs attention**; **Correct and retry** returns only an unissued record to
draft. Never put production issuer keys in Compose files or source control.

## Decision UAT

PortAuth remains the technical decision maker. A business approver may approve
only a request whose recorded PortAuth result is **Permit**; Odoo rejects any
attempt to override **Deny** or **Error**. Approval and rejection are final and
retained. In the offer walkthrough, both Caldwell and Brenner perform their
non-mutating PortAuth checks before the buyer agent proceeds automatically when
both permit. The guided demo does not require a business approval for an
authorized agent action. A technical denial stops the agent before either
company writes an order.

## Audit UAT

As an auditor, verify these read-only screens:

- Caldwell: **PortAuth → Authorization decisions** and **Administrative audit**
- Brenner: **Brenner → Authorization attempts** and **Administrative audit**

Credential issue, status check, revocation, business approval, and business
rejection identify the acting Odoo user and timestamp. Authorization records
retain the native PortAuth audit identifier. Confirm that an ordinary internal
user cannot open these models and that attempts to edit or delete lifecycle
events fail.

The automated native-addon tests create representative pending approval
records and verify the no-override and immutability rules. A production workflow
that requests a business decision must create the pending approval record after
its PortAuth preview; the offer demonstration records its equivalent human
decision in the run event log and `offer-result.json`.

## Six acceptance checks

Configure role-separated users using `scripts/generate_uat_credentials.py` and
`scripts/configure_uat_users.py`; the Caldwell database includes a
`uat.controller` user. Authorization decisions appear under **PortAuth →
Authorization decisions**. Open a decision's **Credential chain** tab to see
the ordered signed chain. Controllers also have a **Controller resolutions**
menu.

| UAT check | How to demonstrate it | Evidence to inspect |
| --- | --- | --- |
| Issuance | Create and issue a root through Credential grants. | Active grant, issuer ID, credential ID, and issuance audit actor. The signed token is returned and stored in the grant. |
| Happy path | Run automatic live S01: `python3 -m simulation.run --scenario S01 --run-id <fresh-id>`. | Four permitted actions commit through remittance without an approval pause. Open the resulting Odoo decisions and inspect their chains and outcomes. |
| Refusal | Run `python3 -m simulation.tests.live_deny_suite --run-id <fresh-id>`, then scenarios S05 and S06 with distinct run IDs. | Native decisions expose the reason and engine audit ID. The suite checks wrong vendor, widening, and malformed-chain refusals; S05 covers the payment limit and S06 covers expiry. Each native decision response must finish within 10 seconds and protected payment state stays unchanged. |
| Revoke | Run `python3 -m simulation.tests.live_security_suite`. | It revokes a root, submits a later action, and checks for a `credential_revoked` denial and signed engine audit. |
| Resolve | As `uat.controller`, open a denied `vendor_payment:register` decision and select **Resolve as Controller**. Open the bill, create a payment through Odoo's ordinary accounting flow, return to the resolution, select the reconciled payment, and choose **Complete and link payment**. | Resolution records the Controller, original refusal, bill, payment, payment creator, and completion time. Another user's payment cannot be linked. The agent denial remains a denial. |
| Export | Open a decision as an auditor or Controller and choose **Export auditor checklist**. | The JSON includes the ordered signed chain, identities, action/resource, verdict/reason, native audit ID, attempts, timestamps, and linked Controller resolution. The chain contains bearer credentials; keep the file private. |

`bash scripts/test_odoo_module.sh` runs native Odoo coverage for the human
resolution and checklist export. For the full live acceptance, use the
integrated-stack steps in [simulation README](../simulation/README.md) and
always choose fresh run IDs.
