"""Run as an administrator through `odoo shell`; stdout is a secret JSON file.

Creates/updates only the capstone demo products and procurement demo account.
The setup shell script captures stdout to an owner-only, gitignored file.
"""

import json

from odoo import Command

line = env.ref("portauth_odoo.purchase_order_line_standard_keyboard")  # noqa: F821
if line.order_id.state != "draft":
    raise ValueError("Guard demo requires a draft RFQ")
for xml_id, layout in (("product_standard_keyboard", "Standard"), ("product_ergonomic_keyboard", "Ergonomic")):
    product = env.ref("portauth_odoo." + xml_id)  # noqa: F821
    for name, value in (("Layout", layout), ("Connection", "USB"), ("Color", "Black"),
                        ("Language", "English"), ("Size", "Full-size")):
        Attribute = env["product.attribute"]  # noqa: F821
        attribute = Attribute.search([("name", "=", "PortAuth " + name)], limit=1)
        if not attribute:
            attribute = Attribute.create({"name": "PortAuth " + name})
        Value = env["product.attribute.value"]  # noqa: F821
        attr_value = Value.search([("attribute_id", "=", attribute.id), ("name", "=", value)], limit=1)
        if not attr_value:
            attr_value = Value.create({"attribute_id": attribute.id, "name": value})
        attribute_line = product.product_tmpl_id.attribute_line_ids.filtered(lambda a: a.attribute_id == attribute)
        if attribute_line:
            attribute_line.write({"value_ids": [Command.set(attr_value.ids)]})
        else:
            product.product_tmpl_id.write({"attribute_line_ids": [Command.create({
                "attribute_id": attribute.id, "value_ids": [Command.set(attr_value.ids)]})]})
agent = env["res.users"].search([("login", "=", "portauth-procurement-demo")], limit=1)  # noqa: F821
values = {
    "name": "PortAuth Procurement Demo", "login": "portauth-procurement-demo",
    "portauth_agent_id": "agent:buyer-procurement",
    "group_ids": [Command.set([env.ref(xml_id).id for xml_id in (  # noqa: F821
        "base.group_user", "purchase.group_purchase_user", "portauth_odoo.group_portauth_agent")])],
}
if agent:
    agent.write(values)
else:
    agent = env["res.users"].create(values)  # noqa: F821
key_name = "PortAuth guarded smoke"
env["res.users.apikeys"].search([("user_id", "=", agent.id), ("name", "=", key_name)]).unlink()  # noqa: F821
api_key = env["res.users.apikeys"].with_user(agent).sudo()._generate(None, key_name, None)  # noqa: F821
scenario = {
    "database": env.cr.dbname, "apiKey": api_key, "vendorRef": line.order_id.partner_id.ref,  # noqa: F821
    "authorizationContext": {"poId": line.order_id.name, "lineId": str(line.id),
                             "originalPrice": line.price_unit, "currency": line.currency_id.name},
    "amount": line.order_id.amount_total,
    "originalProductId": line.product_id.id,
    "substituteProductId": env.ref("portauth_odoo.product_ergonomic_keyboard").id,  # noqa: F821
}
env.cr.commit()  # noqa: F821 -- explicit administrator setup, not an authorization request
print(json.dumps(scenario))
