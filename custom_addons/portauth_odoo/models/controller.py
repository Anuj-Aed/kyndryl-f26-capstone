"""Controller-led human follow-up linked to a refused agent action."""

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class PortAuthControllerResolution(models.Model):
    _name = "portauth.controller.resolution"
    _description = "Controller resolution of a PortAuth refusal"
    _order = "create_date desc, id desc"

    refusal_id = fields.Many2one("portauth.decision", required=True, readonly=True, ondelete="restrict", index=True)
    controller_id = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict", index=True)
    bill_id = fields.Many2one("account.move", required=True, readonly=True, ondelete="restrict", index=True)
    payment_id = fields.Many2one("account.payment", readonly=True, ondelete="restrict")
    reason = fields.Text(required=True)
    state = fields.Selection([("pending", "In progress"), ("completed", "Completed")],
                              required=True, readonly=True, default="pending", index=True)
    completed_at = fields.Datetime(readonly=True)

    _refusal_unique = models.Constraint(
        "UNIQUE(refusal_id)", "A refusal can have only one Controller resolution."
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.user.has_group("portauth_odoo.group_portauth_controller"):
            raise AccessError("Only a PortAuth Controller can start a resolution.")
        for vals in vals_list:
            refusal = self.env["portauth.decision"].browse(vals.get("refusal_id")).exists()
            bill = self.env["account.move"].browse(vals.get("bill_id")).exists()
            if (not refusal or refusal.verdict != "deny" or refusal.operation != "vendor_payment:register"
                    or not bill or bill.move_type != "in_invoice"):
                raise ValidationError("A resolution must link a denied payment decision to its vendor bill.")
            if refusal.resource != f"/vendor-bills/{bill.id}/payments":
                raise ValidationError("The vendor bill does not match the refused resource.")
            vals.update(controller_id=self.env.user.id, state="pending", payment_id=False, completed_at=False)
        return super().create(vals_list)

    def action_open_bill(self):
        self.ensure_one()
        self._require_controller()
        return {"type": "ir.actions.act_window", "name": "Complete payment as Controller",
                "res_model": "account.move", "res_id": self.bill_id.id, "view_mode": "form",
                "target": "current", "context": {"create": False}}

    def action_complete(self):
        self.ensure_one()
        self._require_controller()
        if self.state != "pending":
            raise UserError("This resolution is already complete and cannot be changed.")
        if not self.payment_id:
            raise UserError("Select the payment you created from the vendor bill, then complete this resolution.")
        if self.payment_id.create_uid != self.controller_id:
            raise AccessError("The selected payment was not created under this Controller's login.")
        if (self.payment_id not in self.bill_id._get_reconciled_payments()
                or self.payment_id.state != "paid"):
            raise ValidationError("The selected payment is not reconciled to the refused vendor bill.")
        super(PortAuthControllerResolution, self).write({
            "state": "completed", "completed_at": fields.Datetime.now(),
        })
        return True

    def _require_controller(self):
        self.ensure_one()
        if (not self.env.user.has_group("portauth_odoo.group_portauth_controller")
                or self.controller_id != self.env.user):
            raise AccessError("Only the Controller who started this resolution can continue it.")

    def write(self, vals):
        if set(vals) - {"reason", "payment_id"}:
            raise AccessError("Resolution evidence is changed only by its Controller workflow.")
        for record in self:
            record._require_controller()
            if record.state != "pending":
                raise AccessError("Completed resolutions are immutable.")
        return super().write(vals)

    def unlink(self):
        raise AccessError("Controller resolution evidence is retained for audit.")
