"""Human credential administration and immutable lifecycle audit records."""

import json
import os
import re
from datetime import timezone

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from portauth_chain.credential_admin import (
    CredentialAdminError, introspect_credential, issue_credential, revoke_credential,
)

PERMISSION = re.compile(r"^[A-Za-z0-9_]+:[A-Za-z0-9_]+$")


def _issuer_config():
    return (os.environ.get("PORTAUTH_ISSUER_URL", "http://portauth-issuer:3100"),
            os.environ.get("PORTAUTH_ISSUER_KEY", ""))


class PortAuthAdminEvent(models.Model):
    _name = "portauth.admin.event"
    _description = "PortAuth administrative audit event"
    _order = "create_date desc, id desc"

    action = fields.Selection([
        ("issue", "Credential issued"), ("revoke", "Credential revoked"),
        ("refresh", "Credential status checked"), ("approve", "Business request approved"),
        ("reject", "Business request rejected"),
    ], required=True, readonly=True, index=True)
    actor_id = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict")
    credential_id = fields.Char(readonly=True, index=True)
    approval_id = fields.Many2one("portauth.business.approval", readonly=True, ondelete="restrict")
    detail = fields.Text(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("portauth_internal_audit"):
            raise AccessError("PortAuth audit events are written only by lifecycle actions.")
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError("PortAuth administrative audit events are immutable.")

    def unlink(self):
        raise AccessError("PortAuth administrative audit events are retained.")


class PortAuthCredential(models.Model):
    _name = "portauth.credential"
    _description = "Human-administered PortAuth credential grant"
    _order = "create_date desc, id desc"

    PURPOSE_PERMISSIONS = {
        "procurement_coordination": "purchase_order:write_line\nvendor_order:submit",
        "accounts_payable": "vendor_bill:post\nvendor_payment:register\nvendor_remittance:send",
        "payments": "vendor_payment:register\nvendor_remittance:send",
    }

    name = fields.Char(
        string="Credential name", required=True,
        help="A recognizable business label, such as Procurement agent UAT grant.")
    purpose = fields.Selection([
        ("procurement_coordination", "Procurement coordinator — update and submit orders"),
        ("accounts_payable", "Accounts payable agent — post bills and make payments"),
        ("payments", "Payments agent — register payments and send remittances"),
        ("custom", "Advanced — define custom authority"),
    ], string="Business purpose", required=True, default="custom",
       help="Choose the closest business job. PortAuth fills in its technical permissions.")
    agent_id = fields.Char(
        string="Credential subject (agent ID)", required=True, index=True,
        help="The stable identity written into the credential. This identifies the intended agent but does not deliver the token to it.")
    audience = fields.Selection([
        ("http://portauth-engine:3200", "Caldwell PortAuth"),
        ("http://brenner-engine:3200", "Brenner PortAuth"),
    ], string="Receiving system", required=True, default="http://portauth-engine:3200",
       help="Only this system is intended to accept the credential.")
    permissions_text = fields.Text(
        string="Technical permissions", required=True,
        default="purchase_order:write_line\nvendor_order:submit",
        help="One operation permission per line, for example purchase_order:write_line.")
    restriction_mode = fields.Selection([
        ("none", "No additional restrictions"),
        ("advanced", "Advanced JSON restrictions"),
    ], string="Restrictions", required=True, default="advanced",
       help="Most UAT credentials can use no additional restrictions.")
    constraints_json = fields.Text(
        string="Advanced constraints (JSON)", required=True, default="[]",
        help="A JSON array of typed PortAuth constraints. The issuer validates the final request.")
    valid_until = fields.Datetime(required=True)
    state = fields.Selection([
        ("draft", "Draft"), ("active", "Active"), ("expired", "Expired"),
        ("revoked", "Revoked"), ("error", "Needs attention"),
    ], required=True, default="draft", readonly=True, index=True)
    credential_id = fields.Char(readonly=True, copy=False, index=True)
    issuer_id = fields.Char(readonly=True, copy=False)
    issued_at = fields.Datetime(readonly=True, copy=False)
    revoked_at = fields.Datetime(readonly=True, copy=False)
    revoke_reason = fields.Text(copy=False)
    credential_token = fields.Text(
        string="Issued credential", readonly=True, copy=False,
        groups="portauth_odoo.group_portauth_credential_admin",
        help="Sensitive bearer credential. Share only with its intended agent wallet.")
    last_error = fields.Char(readonly=True, copy=False)
    handoff_state = fields.Selection([
        ("not_issued", "Not issued"),
        ("manual_required", "Manual handoff required"),
        ("unavailable", "No longer usable"),
    ], string="Agent handoff", compute="_compute_handoff_state")
    audit_event_count = fields.Integer(
        string="Audit events", compute="_compute_audit_event_count")

    _credential_unique = models.Constraint(
        "UNIQUE(credential_id)", "An issued credential may be recorded only once.")

    @api.onchange("purpose")
    def _onchange_purpose(self):
        permissions = self.PURPOSE_PERMISSIONS.get(self.purpose)
        if permissions:
            self.permissions_text = permissions
            self.audience = "http://portauth-engine:3200"

    @api.onchange("restriction_mode")
    def _onchange_restriction_mode(self):
        if self.restriction_mode == "none":
            self.constraints_json = "[]"

    def _require_admin(self):
        if not (self.env.is_admin() or self.env.user.has_group("portauth_odoo.group_portauth_credential_admin")):
            raise AccessError("Credential lifecycle actions require the PortAuth credential administrator role.")

    def _compute_audit_event_count(self):
        events = self.env["portauth.admin.event"]
        for record in self:
            record.audit_event_count = (
                events.search_count([("credential_id", "=", record.credential_id)])
                if record.credential_id else 0
            )

    def _compute_handoff_state(self):
        for record in self:
            if record.state == "active" and record.credential_id:
                record.handoff_state = "manual_required"
            elif record.state in {"expired", "revoked"}:
                record.handoff_state = "unavailable"
            else:
                record.handoff_state = "not_issued"

    def action_view_audit(self):
        self.ensure_one()
        self._require_admin()
        if not self.credential_id:
            raise UserError("Issue the credential before viewing its audit history.")
        return {
            "type": "ir.actions.act_window",
            "name": "Credential audit history",
            "res_model": "portauth.admin.event",
            "view_mode": "list",
            "domain": [("credential_id", "=", self.credential_id)],
            "context": {"create": False},
        }

    def _audit(self, action, detail=""):
        self.ensure_one()
        self.env["portauth.admin.event"].sudo().with_context(portauth_internal_audit=True).create({
            "action": action, "actor_id": self.env.user.id,
            "credential_id": self.credential_id or False, "detail": detail,
        })

    def _request_values(self):
        self.ensure_one()
        permissions_text = self.PURPOSE_PERMISSIONS.get(self.purpose, self.permissions_text or "")
        permissions = [item.strip() for item in permissions_text.splitlines() if item.strip()]
        if not permissions or len(permissions) != len(set(permissions)) or any(not PERMISSION.fullmatch(p) for p in permissions):
            raise ValidationError("Permissions must be unique operation names, one per line.")
        try:
            constraints = json.loads("[]" if self.restriction_mode == "none" else self.constraints_json or "")
        except (ValueError, TypeError):
            raise ValidationError("Constraints must be a JSON array.") from None
        if not isinstance(constraints, list) or any(not isinstance(item, dict) for item in constraints):
            raise ValidationError("Constraints must be a JSON array of objects.")
        expiry = fields.Datetime.to_datetime(self.valid_until)
        if not expiry or expiry <= fields.Datetime.now():
            raise ValidationError("Credential expiry must be in the future.")
        return permissions, constraints, expiry.replace(tzinfo=timezone.utc)

    def action_issue(self):
        self.ensure_one()
        self._require_admin()
        if self.state != "draft" or self.credential_id:
            raise UserError("Only a draft grant can be issued.")
        permissions, constraints, expiry = self._request_values()
        issuer_url, issuer_key = _issuer_config()
        try:
            result = issue_credential(
                issuer_url, issuer_key, agent_id=self.agent_id, audience=self.audience,
                permissions=permissions, constraints=constraints, valid_until=expiry)
        except CredentialAdminError as exc:
            self.write({"state": "error", "last_error": str(exc)})
            raise UserError(str(exc)) from None
        self.write({
            "state": "active", "credential_id": result["credentialId"],
            "credential_token": result["credential"], "issuer_id": result["issuerId"],
            "issued_at": fields.Datetime.now(), "last_error": False,
        })
        self._audit(
            "issue",
            "Issued for subject %s and audience %s; token stored in Odoo, manual agent handoff required."
            % (self.agent_id, self.audience),
        )
        return True

    def action_reset_draft(self):
        self.ensure_one()
        self._require_admin()
        if self.state != "error" or self.credential_id:
            raise UserError("Only a failed, unissued grant can be returned to draft.")
        self.write({"state": "draft", "last_error": False})
        return True

    def action_revoke(self):
        self.ensure_one()
        self._require_admin()
        if self.state not in {"active", "expired"} or not self.credential_id:
            raise UserError("Only an issued credential can be revoked.")
        issuer_url, issuer_key = _issuer_config()
        try:
            revoke_credential(issuer_url, issuer_key, self.credential_id, self.revoke_reason or "Revoked in Caldwell Odoo")
        except CredentialAdminError as exc:
            self.write({"last_error": str(exc)})
            raise UserError(str(exc)) from None
        self.write({"state": "revoked", "revoked_at": fields.Datetime.now(), "last_error": False})
        self._audit("revoke", self.revoke_reason or "Revoked in Caldwell Odoo")
        return True

    def action_refresh_status(self):
        self.ensure_one()
        self._require_admin()
        if not self.credential_id:
            raise UserError("Issue the credential before checking its status.")
        issuer_url, _ = _issuer_config()
        try:
            result = introspect_credential(issuer_url, self.credential_id)
        except CredentialAdminError as exc:
            self.write({"last_error": str(exc)})
            raise UserError(str(exc)) from None
        state = "active" if result["active"] else ("revoked" if result.get("revoked") else "expired")
        self.write({"state": state, "last_error": False,
                    "revoked_at": fields.Datetime.now() if state == "revoked" and not self.revoked_at else self.revoked_at})
        self._audit("refresh", "Issuer reported state %s." % state)
        return True

    @api.model_create_multi
    def create(self, vals_list):
        self._require_admin()
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get("install_mode"):
            self._require_admin()
        protected = {"agent_id", "audience", "permissions_text", "constraints_json", "valid_until"}
        if protected & set(vals) and any(record.state != "draft" for record in self):
            raise AccessError("Issued credential scope is immutable; revoke it and create a new grant.")
        return super().write(vals)

    def unlink(self):
        if any(record.state != "draft" for record in self):
            raise AccessError("Issued credential records are retained for audit.")
        self._require_admin()
        return super().unlink()


class PortAuthBusinessApproval(models.Model):
    _name = "portauth.business.approval"
    _description = "Human business decision after PortAuth verification"
    _order = "create_date desc, id desc"

    name = fields.Char(required=True)
    operation = fields.Char(required=True, readonly=True, index=True)
    resource = fields.Char(required=True, readonly=True)
    request_json = fields.Text(required=True, readonly=True)
    portauth_status = fields.Selection([
        ("permit", "Permit"), ("deny", "Deny"), ("error", "Error"),
    ], required=True, readonly=True, index=True)
    portauth_audit_id = fields.Char(readonly=True, index=True)
    state = fields.Selection([
        ("pending", "Pending"), ("approved", "Approved"), ("rejected", "Rejected"),
    ], required=True, default="pending", readonly=True, index=True)
    decided_by = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    decided_at = fields.Datetime(readonly=True)
    reason = fields.Text()

    def _require_approver(self):
        if not (self.env.is_admin() or self.env.user.has_group("portauth_odoo.group_portauth_approver")):
            raise AccessError("This action requires the PortAuth business approver role.")

    def _decide(self, state):
        self.ensure_one()
        self._require_approver()
        if self.state != "pending":
            raise UserError("This request already has a human decision.")
        if state == "approved" and self.portauth_status != "permit":
            raise AccessError("A human decision cannot override a PortAuth denial or error.")
        super(PortAuthBusinessApproval, self).write({
            "state": state, "decided_by": self.env.user.id, "decided_at": fields.Datetime.now(),
        })
        self.env["portauth.admin.event"].sudo().with_context(portauth_internal_audit=True).create({
            "action": "approve" if state == "approved" else "reject", "actor_id": self.env.user.id,
            "approval_id": self.id, "detail": self.reason or self.name,
        })
        return True

    def action_approve(self):
        return self._decide("approved")

    def action_reject(self):
        return self._decide("rejected")

    def write(self, vals):
        if set(vals) - {"reason"}:
            raise AccessError("Business approval records are changed only through approve or reject actions.")
        self._require_approver()
        return super().write(vals)

    def unlink(self):
        raise AccessError("Business approval decisions are retained for audit.")
