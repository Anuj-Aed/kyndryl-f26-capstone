"""Admin-environment helpers that seed the canonical W1.4 finance scenario.

Plain functions over an `env`; no HTTP and no commit. Callers (the
`portauth.finance.scenario` model, `scripts/seed_canonical.py`) own the
transaction. Everything is find-or-create so a re-run changes nothing.
"""

from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError

from portauth_chain.profiles import AGENTS

AGENT_LOGINS = {
    "coordinator": "portauth-coordinator",
    "procurement": "portauth-procurement",
    "ap": "portauth-ap",
    "payments": "portauth-payments",
}
ROLE_GROUPS = {
    "coordinator": (),
    "procurement": ("purchase.group_purchase_user",),
    "ap": ("account.group_account_invoice",),
    "payments": ("account.group_account_invoice",),
}
BASE_AGENT_GROUPS = ("base.group_user", "portauth_odoo.group_portauth_agent")

ATTRIBUTES = ("Layout", "Connection", "Color", "Language", "Size")
# Mirrors simulation/data/shared/products.csv; the simulation package is not mounted in Odoo.
PRODUCT_ATTRIBUTES = {
    "KEYBOARD-STANDARD": ("portauth_odoo.product_standard_keyboard", ("Standard", "USB", "Black", "English", "Full-size")),
    "KEYBOARD-ERGONOMIC": ("portauth_odoo.product_ergonomic_keyboard", ("Ergonomic", "USB", "Black", "English", "Full-size")),
}
JOURNALS = {"BNK1": "Operating bank", "BNK2": "Secondary bank"}
CANONICAL_BILL_REF = "BR-INV-CANONICAL"
OUTSTANDING_ACCOUNT = {
    "code": "PAOP1", "name": "PortAuth outstanding payments",
    "account_type": "asset_current", "reconcile": True,
}


def _outstanding_payments_account(env, company):
    """The generic chart's outstanding-payments account, else our own PAOP1."""
    chart = env["account.chart.template"].with_context(allowed_company_ids=company.root_id.ids)
    account = chart.ref("account_journal_payment_credit_account_id", raise_if_not_found=False)
    if account:
        return account
    Account = env["account.account"].with_company(company)
    return Account.search([("code", "=", OUTSTANDING_ACCOUNT["code"])], limit=1) or Account.create(
        dict(OUTSTANDING_ACCOUNT, company_ids=[Command.set(company.ids)]))


def ensure_journal(env, code, name):
    company = env.company
    journal = env["account.journal"].search(
        [("code", "=", code), ("company_id", "=", company.id)], limit=1)
    if not journal:
        journal = env["account.journal"].create(
            {"name": name, "code": code, "type": "bank", "company_id": company.id})
    if journal.type != "bank":
        raise UserError(f"Journal {code} exists but is not a bank journal.")
    if (journal.currency_id or company.currency_id) != company.currency_id:
        raise UserError(f"Journal {code} is not in the company currency.")
    for method_line in journal.outbound_payment_method_line_ids.filtered(lambda l: not l.payment_account_id):
        method_line.payment_account_id = _outstanding_payments_account(env, company)
    return journal


def ensure_agents(env):
    users = {}
    for role, login in AGENT_LOGINS.items():
        groups = BASE_AGENT_GROUPS + ROLE_GROUPS[role]
        values = {
            "name": "PortAuth " + role.title(), "login": login,
            "portauth_agent_id": AGENTS[role],
            "group_ids": [Command.set([env.ref(xml_id).id for xml_id in groups])],
        }
        user = env["res.users"].search([("login", "=", login)], limit=1)
        if user:
            user.write(values)
        else:
            user = env["res.users"].create(values)
        users[role] = user
    return users


def ensure_product_attributes(env, product, values):
    for name, value in values.items():
        attribute = env["product.attribute"].search([("name", "=", "PortAuth " + name)], limit=1) \
            or env["product.attribute"].create({"name": "PortAuth " + name})
        attr_value = env["product.attribute.value"].search(
            [("attribute_id", "=", attribute.id), ("name", "=", value)], limit=1) \
            or env["product.attribute.value"].create({"attribute_id": attribute.id, "name": value})
        template = product.product_tmpl_id
        attribute_line = template.attribute_line_ids.filtered(lambda a: a.attribute_id == attribute)
        if attribute_line:
            attribute_line.write({"value_ids": [Command.set(attr_value.ids)]})
        else:
            template.write({"attribute_line_ids": [Command.create({
                "attribute_id": attribute.id, "value_ids": [Command.set(attr_value.ids)]})]})


def _ensure_canonical_bill(env, line):
    order = line.order_id
    Move = env["account.move"]
    bill = Move.search([
        ("move_type", "=", "in_invoice"), ("partner_id", "=", order.partner_id.id),
        ("ref", "=", CANONICAL_BILL_REF)], order="id", limit=1)
    if bill:
        return bill
    return Move.create({
        "move_type": "in_invoice", "partner_id": order.partner_id.id, "ref": CANONICAL_BILL_REF,
        "invoice_date": fields.Date.context_today(Move),
        "invoice_payment_term_id": env.ref("account.account_payment_term_immediate").id,
        "invoice_line_ids": [Command.create({
            "product_id": line.product_id.id, "name": line.name,
            "quantity": line.product_qty, "price_unit": line.price_unit,
            "product_uom_id": line.product_uom_id.id,
            "tax_ids": [Command.clear()], "purchase_line_id": line.id,
        })],
    })


def ensure_canonical(env):
    vendor = env.ref("portauth_odoo.partner_keyboard_vendor")
    products = {}
    for ref, (xml_id, values) in PRODUCT_ATTRIBUTES.items():
        product = env.ref(xml_id)
        ensure_product_attributes(env, product, dict(zip(ATTRIBUTES, values)))
        products[ref] = product
    journals = {code: ensure_journal(env, code, name) for code, name in JOURNALS.items()}
    agents = ensure_agents(env)
    line = env.ref("portauth_odoo.purchase_order_line_standard_keyboard")
    bill = _ensure_canonical_bill(env, line)
    return {
        "vendor_id": vendor.id,
        "product_ids": {ref: product.id for ref, product in products.items()},
        "po_id": line.order_id.id,
        "line_id": line.id,
        "bill_id": bill.id,
        "journal_ids": {code: journal.id for code, journal in journals.items()},
        "agent_ids": {role: user.id for role, user in agents.items()},
    }


def rotate_keys(env, agents, name, *, days=1):
    """Replace each user's `name` API key with a fresh one expiring in `days`."""
    Keys = env["res.users.apikeys"]
    expiry = fields.Datetime.now() + timedelta(days=days)
    keys = {}
    for role, user in agents.items():
        Keys.sudo().search([("user_id", "=", user.id), ("name", "=", name)]).unlink()
        keys[role] = Keys.with_user(user).sudo()._generate(None, name, expiry)
    env.registry.clear_cache()
    return keys
