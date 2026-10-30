"""Executed only in the isolated supplier database by setup_brenner_odoo.sh."""
import os
usd = env.ref('base.USD')
usd.active = True
env.company.write({'name': 'Brenner Office Supply', 'currency_id': usd.id})
admin = env.ref('base.user_admin')
admin.write({'name': 'Brenner local administrator', 'password': os.environ['BRENNER_TRIAL_PASSWORD']})
env.cr.commit()
print('Brenner company and local administrator configured.')
