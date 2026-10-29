"""Run as an administrator through `odoo shell`; stdout is a secret JSON file.

Seeds the canonical W1.4 finance scenario (vendor, products, PO-1001, draft
bill, bank journals, four role agents) and issues fresh short-lived API keys.
The wrapper script captures stdout to an owner-only, gitignored file.
"""

import json

from odoo.addons.portauth_odoo import finance_seed  # noqa: F401

records = env["portauth.finance.scenario"].ensure_canonical()  # noqa: F821
agents = finance_seed.ensure_agents(env)  # noqa: F821
agent_keys = finance_seed.rotate_keys(env, agents, "PortAuth canonical")  # noqa: F821
admin = env.ref("base.user_admin")  # noqa: F821
setup_key = finance_seed.rotate_keys(env, {"admin": admin}, "PortAuth finance setup")["admin"]  # noqa: F821
output = {
    "database": env.cr.dbname,  # noqa: F821
    "setup_key": setup_key,
    "agents": {role: {"login": user.login, "agent_id": user.portauth_agent_id, "api_key": agent_keys[role]}
               for role, user in agents.items()},
    "records": records,
}
env.cr.commit()  # noqa: F821 -- explicit administrator setup, not an authorization request
print(json.dumps(output))
