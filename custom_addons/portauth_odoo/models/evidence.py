from odoo import api, fields, models
from odoo.exceptions import AccessError


class PortAuthDecision(models.Model):
    _name = "portauth.decision"
    _description = "PortAuth authorization decision"
    _order = "create_date desc, id desc"

    name = fields.Char(string="Local decision ID", required=True, readonly=True, copy=False, index=True)
    idempotency_key = fields.Char(required=True, readonly=True, copy=False, index=True)
    presenter_id = fields.Char(required=True, readonly=True, index=True)
    operation = fields.Char(required=True, readonly=True, index=True)
    resource = fields.Char(required=True, readonly=True)
    request_fingerprint = fields.Char(required=True, readonly=True)
    chain_json = fields.Text(string="Credential chain", required=True, readonly=True)
    issuers_json = fields.Text(string="Issuers", required=True, readonly=True)
    permissions_json = fields.Text(string="Permissions", required=True, readonly=True)
    context_json = fields.Text(string="Request context", required=True, readonly=True)
    verdict = fields.Selection(
        [("pending", "Pending"), ("permit", "Permit"), ("deny", "Deny"), ("error", "Error")],
        required=True, readonly=True, default="pending", index=True,
    )
    failing_constraint = fields.Char(readonly=True)
    engine_audit_id = fields.Char(string="Engine audit ID", readonly=True, index=True)
    engine_response_json = fields.Text(string="Engine response", readonly=True)
    final_outcome = fields.Selection(
        [
            ("pending", "Pending"), ("committed", "Committed"),
            ("rolled_back", "Rolled back"), ("denied", "Denied"), ("error", "Error"),
        ],
        required=True, readonly=True, default="pending", index=True,
    )
    business_result_json = fields.Text(string="Committed business result", readonly=True)
    attempt_ids = fields.One2many("portauth.attempt", "decision_id", readonly=True)

    _idempotency_unique = models.Constraint(
        "UNIQUE(idempotency_key)", "An idempotency key can identify only one PortAuth decision."
    )
    _local_id_unique = models.Constraint(
        "UNIQUE(name)", "The local PortAuth decision ID must be unique."
    )

    @api.model
    @api.readonly
    def lookup_native(self, idempotency_key):
        """Return native evidence for the authenticated presenter and exact key."""
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise AccessError("A valid idempotency key is required.")
        presenter = self.env.user.sudo().portauth_agent_id
        is_auditor = self.env.user.has_group("base.group_system")
        if not presenter and not is_auditor:
            raise AccessError("PortAuth evidence lookup requires an authenticated agent or auditor.")
        decision = self.sudo().search([("idempotency_key", "=", idempotency_key)], limit=1)
        if not decision or (not is_auditor and decision.presenter_id != presenter):
            raise AccessError("No PortAuth evidence is available for this key and presenter.")
        return decision._native_result()

    def _native_result(self):
        self.ensure_one()
        status = {"permit": "PERMIT", "deny": "DENY", "error": "ERROR", "pending": "ERROR"}[self.verdict]
        return {
            "status": status,
            "constraint": self.failing_constraint or "",
            "decision_id": self.name,
            "audit_record_id": self.engine_audit_id or "",
            "outcome": self.final_outcome,
            "attempts": [
                {"number": attempt.attempt_number, "outcome": attempt.outcome}
                for attempt in self.attempt_ids.sorted("attempt_number")
            ],
        }


class PortAuthAttempt(models.Model):
    _name = "portauth.attempt"
    _description = "PortAuth business transaction attempt"
    _order = "decision_id, attempt_number"

    decision_id = fields.Many2one(
        "portauth.decision", required=True, readonly=True, ondelete="cascade", index=True
    )
    request_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    attempt_number = fields.Integer(required=True, readonly=True)
    outcome = fields.Selection(
        [
            ("pending", "Pending"), ("committed", "Committed"),
            ("rolled_back", "Rolled back"), ("denied", "Denied"),
            ("error", "Error"), ("replayed", "Replayed"),
        ],
        required=True, readonly=True, default="pending", index=True,
    )
    started_at = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now)
    finished_at = fields.Datetime(readonly=True)
    detail = fields.Char(readonly=True)

    _request_unique = models.Constraint(
        "UNIQUE(request_id)", "The PortAuth attempt request ID must be unique."
    )
    _decision_attempt_unique = models.Constraint(
        "UNIQUE(decision_id, attempt_number)", "Attempt numbers must be unique within a decision."
    )


class PortAuthTrustedIssuer(models.Model):
    _name = "portauth.trusted_issuer"
    _description = "PortAuth trusted credential issuer"
    _order = "issuer_id"

    name = fields.Char(required=True)
    issuer_id = fields.Char(required=True, readonly=True, index=True)
    jwks_uri = fields.Char(string="JWKS URI", required=True, readonly=True)
    public_key_json = fields.Text(string="Pinned public key", readonly=True)
    active = fields.Boolean(default=True, required=True)

    _issuer_unique = models.Constraint(
        "UNIQUE(issuer_id)", "A PortAuth trusted issuer can be registered only once."
    )
