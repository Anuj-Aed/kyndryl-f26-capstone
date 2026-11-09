import os

import odoo
from odoo import api, fields, models
from odoo.exceptions import AccessError

from portauth_chain import profiles

from .. import finance_seed

BINDING_FIELDS = (
    "namespace", "database", "po_ref", "po_id", "line_id", "bill_id",
    "original_product_id", "substitute_product_id", "journal_ids", "api_keys",
)
STATE_FIELDS = (
    "posted_bill_count", "payment_count", "po_unit_price", "product_ref",
    "bill_total", "bill_state", "bill_residual", "payment_total",
)


class PortAuthFinanceScenario(models.Model):
    _name = "portauth.finance.scenario"
    _description = "PortAuth finance scenario seeding (administrators only)"

    _namespace_unique = models.Constraint("UNIQUE(namespace)", "Simulation namespace already exists")

    namespace = fields.Char(required=True, index=True)
    # Many2one defaults to ondelete set-null, so deleting a record never frees the namespace.
    po_id = fields.Many2one("purchase.order")
    line_id = fields.Many2one("purchase.order.line")
    bill_id = fields.Many2one("account.move")
    original_product_id = fields.Many2one("product.product")
    substitute_product_id = fields.Many2one("product.product")
    original_product_ref = fields.Char()
    original_price = fields.Float()
    substitute_product_ref = fields.Char()

    def _require_admin(self):
        if not self.env.is_admin():
            raise AccessError("Only administrators may use the finance scenario.")

    @api.model
    def ensure_canonical(self):
        self._require_admin()
        return finance_seed.ensure_canonical(self.env)

    @api.model
    def prepare_scenario(self, request):
        self._require_admin()
        binding = finance_seed.create_scenario(self.env, request)
        return {field: binding[field] for field in BINDING_FIELDS}

    @api.readonly
    @api.model
    def scenario_state(self, namespace):
        self._require_admin()
        state = finance_seed.scenario_state(self.env, namespace)
        return {field: state[field] for field in STATE_FIELDS}

    @api.readonly
    @api.model
    def observed_payment(self, namespace):
        self._require_admin()
        scenario = self.search([("namespace", "=", namespace)], limit=1)
        bill = scenario.bill_id
        payments = finance_seed.active_payments(bill) if bill else self.env["account.payment"]
        if (not scenario or bill.state != "posted" or not bill.currency_id.is_zero(bill.amount_residual)
                or len(payments) != 1):
            raise AccessError("No single reconciled payment exists for this namespace.")
        decisions = self.env["portauth.decision"].search([
            ("operation", "=", "vendor_payment:register"),
            ("resource", "=", f"/vendor-bills/{bill.id}/payments"),
            ("presenter_id", "=", profiles.AGENTS["payments"]), ("final_outcome", "=", "committed")])
        if len(decisions) != 1 or not self.env["portauth.receipt"].search_count([("decision_id", "=", decisions.id)]):
            raise AccessError("No atomic payment receipt exists for this namespace.")
        return {"committed": True, "payment_ref": str(payments.id), "bill_ref": str(bill.id),
                "amount": finance_seed.decimal_string(payments.amount, bill.currency_id.decimal_places),
                "currency": payments.currency_id.name, "journal_code": payments.journal_id.code}

    @api.readonly
    @api.model
    def finance_preflight(self):
        self._require_admin()
        checks = finance_seed.preflight_checks(self.env)
        module = self.env["ir.module.module"].sudo().search([("name", "=", "portauth_odoo")], limit=1)
        return {
            "capabilities": sorted(name for name, passed in checks.items() if passed),
            "audience": os.environ.get("PORTAUTH_EVALUATOR_ID", profiles.BUYER_AUDIENCE),
            "versions": {"odoo": odoo.release.version, "portauth_odoo": module.latest_version or ""},
        }
