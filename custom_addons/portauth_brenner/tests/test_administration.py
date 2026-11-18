from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestBrennerAdministration(TransactionCase):
    def test_guided_business_purpose_generates_technical_authority(self):
        grant = self.env["brenner.credential"].create({
            "name": "Guided supplier grant",
            "purpose": "supplier_order",
            "agent_id": "agent:guided-supplier",
            "audience": "http://brenner-engine:3200",
            "permissions_text": "ignored:for_preset",
            "restriction_mode": "none",
            "constraints_json": "not used for an unrestricted preset",
            "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })
        issued = {
            "credentialId": "urn:uuid:brenner-guided", "credential": "header.payload.signature",
            "issuerId": "http://portauth-issuer:3100", "validFrom": "2026-11-03T00:00:00Z",
            "validUntil": "2026-11-04T00:00:00Z",
        }
        with patch(
            "odoo.addons.portauth_brenner.models.administration.issue_credential",
            return_value=issued,
        ) as issue:
            grant.action_issue()
        self.assertEqual(issue.call_args.kwargs["permissions"], ["vendor_order:submit"])
        self.assertEqual(issue.call_args.kwargs["constraints"], [])

    def test_issue_revoke_and_no_human_override(self):
        grant = self.env["brenner.credential"].create({
            "name": "Supplier authority", "agent_id": "agent:supplier",
            "audience": "http://brenner-engine:3200", "permissions_text": "vendor_order:submit",
            "constraints_json": "[]", "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })
        issued = {"credentialId": "urn:uuid:brenner-test", "credential": "header.payload.signature",
                  "issuerId": "http://portauth-issuer:3100", "validFrom": "2026-11-03T00:00:00Z",
                  "validUntil": "2026-11-04T00:00:00Z"}
        with patch("odoo.addons.portauth_brenner.models.administration.issue_credential", return_value=issued):
            grant.action_issue()
        self.assertEqual(grant.handoff_state, "manual_required")
        self.assertEqual(grant.state, "active")
        with patch("odoo.addons.portauth_brenner.models.administration.revoke_credential", return_value={"revoked": True}):
            grant.action_revoke()
        self.assertEqual(grant.state, "revoked")
        self.assertEqual(self.env["brenner.admin.event"].search_count([("credential_id", "=", grant.credential_id)]), 2)

        denied = self.env["brenner.business.approval"].create({
            "name": "Denied", "operation": "vendor_order:submit", "resource": "/orders/1",
            "request_json": "{}", "portauth_status": "deny", "portauth_audit_id": "audit-deny",
        })
        with self.assertRaises(AccessError):
            denied.action_approve()
        denied.action_reject()
        self.assertEqual(denied.state, "rejected")

    def test_credential_admin_role_can_issue_and_records_the_real_actor(self):
        user = self.env["res.users"].create({
            "name": "Brenner credential administrator",
            "login": "brenner-credential-role-test",
            "group_ids": [Command.set([
                self.env.ref("portauth_brenner.group_portauth_credential_admin").id,
            ])],
        })
        grant = self.env["brenner.credential"].with_user(user).create({
            "name": "Role-tested supplier grant",
            "purpose": "supplier_order",
            "agent_id": "agent:brenner-role-test",
            "audience": "http://brenner-engine:3200",
            "permissions_text": "vendor_order:submit",
            "restriction_mode": "none",
            "constraints_json": "[]",
            "valid_until": fields.Datetime.now() + timedelta(hours=1),
        })
        issued = {
            "credentialId": "urn:uuid:brenner-credential-role-test",
            "credential": "header.payload.signature",
            "issuerId": "http://portauth-issuer:3100",
            "validFrom": "2026-11-03T00:00:00Z",
            "validUntil": "2026-11-04T00:00:00Z",
        }
        with patch(
            "odoo.addons.portauth_brenner.models.administration.issue_credential",
            return_value=issued,
        ):
            grant.action_issue()
        event = self.env["brenner.admin.event"].search([
            ("credential_id", "=", issued["credentialId"]),
        ])
        self.assertEqual(grant.state, "active")
        self.assertEqual(event.actor_id, user)
        self.assertEqual(grant.audit_event_count, 1)
        audit_action = grant.action_view_audit()
        self.assertEqual(audit_action["res_model"], "brenner.admin.event")
        self.assertEqual(audit_action["domain"], [("credential_id", "=", issued["credentialId"])])
