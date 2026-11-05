# Odoo credential, approval, and audit UAT

The Caldwell and Brenner addons expose three separate human roles. Assign them
from **Settings → Users & Companies → Users** before testing:

- **PortAuth Credential Administrator** creates, issues, checks, and revokes
  grants. Only this role can reveal the issued bearer credential.
- **PortAuth Business Approver** approves or rejects a pending business request.
- **PortAuth Auditor** has read-only access to authorization and administrative
  history. Ordinary internal users cannot read the protected audit records.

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
non-mutating PortAuth checks before the explicit human Approve/Reject step.
Rejecting prevents both order writes; a technical denial never reaches the
human approval step.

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
