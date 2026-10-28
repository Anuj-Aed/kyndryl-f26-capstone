from odoo import api, models
from odoo.exceptions import AccessError

from .. import finance_seed


class PortAuthFinanceScenario(models.Model):
    _name = "portauth.finance.scenario"
    _description = "PortAuth finance scenario seeding (administrators only)"

    @api.model
    def ensure_canonical(self):
        if not self.env.is_admin():
            raise AccessError("Only administrators may seed the finance scenario.")
        return finance_seed.ensure_canonical(self.env)
