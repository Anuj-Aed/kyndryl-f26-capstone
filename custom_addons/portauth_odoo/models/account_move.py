from odoo import models

from .. import finance_guard, guard, ingress

OPERATION = finance_guard.POST_OPERATION


class AccountMove(models.Model):
    _inherit = "account.move"

    def action_post(self):
        # Odoo posts a payment's own entry through this method while an already
        # authorized payment runs; that inner post is part of the verified action.
        if not ingress.is_agent(self.env.user) or finance_guard.in_authorized_mutation():
            return super().action_post()
        headers = guard.request_headers(OPERATION)
        if len(self) != 1:
            guard.reject(OPERATION, "unsupported_bill_batch", headers=headers)
        return finance_guard.execute(
            self.env, operation=OPERATION, resource=finance_guard.bill_resource(self),
            fingerprint_data={"billId": str(self.id)}, action=lambda: self._portauth_post(headers))

    def _post(self, soft=True):
        # action_post is the agents' only authorized posting route. Other public
        # routes (action_validate_moves_with_confirmation, validate.account.move)
        # reach this method outside the window opened after verification.
        if ingress.is_agent(self.env.user) and not finance_guard.in_authorized_mutation():
            guard.reject(OPERATION, "unsupported_post_route", headers=ingress.current())
        return super()._post(soft=soft)

    def _portauth_post(self, headers):
        with self.env.cr.savepoint():
            self.check_access("write")
            # Lock the bill, then its PO and lines in the PO adapter's order, so
            # neither side can change between derivation and posting.
            self.env.flush_all()
            self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [self.id])
            order_ids = sorted(self.invoice_line_ids.purchase_line_id.order_id.ids)
            if order_ids:
                self.env.cr.execute(
                    "SELECT id FROM purchase_order WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(order_ids)])
                self.env.cr.execute(
                    "SELECT id FROM purchase_order_line WHERE order_id IN %s ORDER BY id FOR UPDATE",
                    [tuple(order_ids)])
            self.env.invalidate_all()
            candidate = finance_guard.bill_candidate(self, headers, OPERATION, expected_state="draft")
            resource = finance_guard.bill_resource(self)
            guard.require_authorized(self.env, OPERATION, resource, candidate.context)
            with finance_guard.authorized_mutation():
                result = super().action_post()
            # Flush recomputations before comparing what was actually persisted
            # with the bill the engine allowed. No second verifier call.
            self.env.flush_all()
            if self.state != "posted" or finance_guard.bill_snapshot(self) != candidate.snapshot:
                guard.reject(OPERATION, "authorized_state_changed", headers=headers)
            return result
