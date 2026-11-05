from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPortAuthAdministration(TransactionCase):
    def grant(self):
        return self.env["portauth.credential"].create({
            "name": "Keyboard purchasing authority", "agent_id": "agent:buyer-coordinator",
            "audience": "http://portauth-engine:3200",
            "permissions_text": "purchase_order:write_line\nvendor_order:submit",
            "constraints_json": "[]", "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })

    def test_admin_issues_refreshes_and_revokes_with_immutable_audit(self):
        grant = self.grant()
        issued = {"credentialId": "urn:uuid:admin-test", "credential": "header.payload.signature",
                  "issuerId": "http://portauth-issuer:3100", "validFrom": "2026-11-03T00:00:00Z",
                  "validUntil": "2026-11-04T00:00:00Z"}
        with patch("odoo.addons.portauth_odoo.models.administration.issue_credential", return_value=issued):
            grant.action_issue()
        self.assertEqual((grant.state, grant.credential_id), ("active", "urn:uuid:admin-test"))
        self.assertEqual(grant.handoff_state, "manual_required")
        self.assertEqual(self.env["portauth.admin.event"].search([("credential_id", "=", grant.credential_id)]).action, "issue")
        with self.assertRaises(AccessError):
            grant.write({"permissions_text": "vendor_payment:register"})
        with patch("odoo.addons.portauth_odoo.models.administration.revoke_credential", return_value={"revoked": True}):
            grant.revoke_reason = "Assignment ended"
            grant.action_revoke()
        self.assertEqual(grant.state, "revoked")
        self.assertEqual(grant.handoff_state, "unavailable")
        self.assertEqual(self.env["portauth.admin.event"].search_count([("credential_id", "=", grant.credential_id)]), 2)
        with self.assertRaises(AccessError):
            self.env["portauth.admin.event"].search([], limit=1).unlink()

    def test_guided_business_purpose_generates_technical_authority(self):
        grant = self.env["portauth.credential"].create({
            "name": "Guided procurement grant",
            "purpose": "procurement_coordination",
            "agent_id": "agent:guided-procurement",
            "audience": "http://portauth-engine:3200",
            "permissions_text": "ignored:for_preset",
            "restriction_mode": "none",
            "constraints_json": "not used for an unrestricted preset",
            "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })
        issued = {
            "credentialId": "urn:uuid:guided-test", "credential": "header.payload.signature",
            "issuerId": "http://portauth-issuer:3100", "validFrom": "2026-11-03T00:00:00Z",
            "validUntil": "2026-11-04T00:00:00Z",
        }
        with patch(
            "odoo.addons.portauth_odoo.models.administration.issue_credential",
            return_value=issued,
        ) as issue:
            grant.action_issue()
        self.assertEqual(
            issue.call_args.kwargs["permissions"],
            ["purchase_order:write_line", "vendor_order:submit"],
        )
        self.assertEqual(issue.call_args.kwargs["constraints"], [])

    def test_human_approval_cannot_override_portauth_denial(self):
        denied = self.env["portauth.business.approval"].create({
            "name": "Rejected credential", "operation": "purchase_order:write_line",
            "resource": "/purchase-orders/PO-1/lines/1", "request_json": "{}",
            "portauth_status": "deny", "portauth_audit_id": "audit-deny",
        })
        with self.assertRaises(AccessError):
            denied.action_approve()
        denied.action_reject()
        self.assertEqual(denied.state, "rejected")

    def test_credential_admin_role_can_issue_and_records_the_real_actor(self):
        user = self.env["res.users"].create({
            "name": "Credential administrator",
            "login": "credential-role-test",
            "group_ids": [Command.set([
                self.env.ref("portauth_odoo.group_portauth_credential_admin").id,
            ])],
        })
        grant = self.env["portauth.credential"].with_user(user).create({
            "name": "Role-tested grant",
            "purpose": "procurement_coordination",
            "agent_id": "agent:role-test",
            "audience": "http://portauth-engine:3200",
            "permissions_text": "purchase_order:write_line\nvendor_order:submit",
            "restriction_mode": "none",
            "constraints_json": "[]",
            "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })
        issued = {
            "credentialId": "urn:uuid:credential-role-test",
            "credential": "header.payload.signature",
            "issuerId": "http://portauth-issuer:3100",
            "validFrom": "2026-11-03T00:00:00Z",
            "validUntil": "2026-11-04T00:00:00Z",
        }
        with patch(
            "odoo.addons.portauth_odoo.models.administration.issue_credential",
            return_value=issued,
        ):
            grant.action_issue()
        event = self.env["portauth.admin.event"].search([
            ("credential_id", "=", issued["credentialId"]),
        ])
        self.assertEqual(grant.state, "active")
        self.assertEqual(event.actor_id, user)
        self.assertEqual(grant.audit_event_count, 1)
        audit_action = grant.action_view_audit()
        self.assertEqual(audit_action["res_model"], "portauth.admin.event")
        self.assertEqual(audit_action["domain"], [("credential_id", "=", issued["credentialId"])])

    def test_ordinary_user_cannot_administer_credentials_or_approvals(self):
        user = self.env["res.users"].create({"name": "Ordinary user", "login": "ordinary-admin-test"})
        with self.assertRaises(AccessError):
            self.env["portauth.credential"].with_user(user).create({
                "name": "No", "agent_id": "agent:no", "permissions_text": "x:y",
                "constraints_json": "[]", "valid_until": fields.Datetime.now() + timedelta(hours=1),
            })
        approval = self.env["portauth.business.approval"].create({
            "name": "Allowed request", "operation": "x:y", "resource": "/x",
            "request_json": "{}", "portauth_status": "permit", "portauth_audit_id": "audit-ok",
        })
        with self.assertRaises(AccessError):
            approval.with_user(user).action_approve()
