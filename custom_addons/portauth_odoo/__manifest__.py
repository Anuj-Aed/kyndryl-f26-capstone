{
    "name": "PortAuth Odoo",
    "summary": "Enforce scoped AI-agent authorization in Odoo",
    "version": "19.0.1.4.0",
    "category": "Technical",
    "author": "Capstone Team",
    "license": "LGPL-3",
    "depends": ["purchase", "account", "payment", "rpc"],
    "data": [
        "security/portauth_security.xml",
        "security/ir.model.access.csv",
        "data/procurement_scenario_data.xml",
    ],
    "installable": True,
    "application": False,
}
