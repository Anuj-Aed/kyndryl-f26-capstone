{
    "name": "PortAuth Odoo",
    "summary": "Company-neutral scoped AI-agent authorization for Odoo",
    "version": "19.0.2.0.0",
    "category": "Technical",
    "author": "Capstone Team",
    "license": "LGPL-3",
    "depends": ["purchase", "sale_management", "account", "payment", "rpc"],
    "data": [
        "security/portauth_security.xml",
        "security/ir.model.access.csv",
        "data/procurement_scenario_data.xml",
        "views/portauth_administration.xml",
        "views/portauth_controller.xml",
        "views/supplier.xml",
    ],
    "installable": True,
    "application": False,
}
