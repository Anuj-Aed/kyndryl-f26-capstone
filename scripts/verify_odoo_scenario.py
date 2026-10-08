"""Assertions executed by ``odoo shell`` for the deterministic demo scenario."""

from math import isclose


def require(condition, message):
    if not condition:
        raise AssertionError(message)


vendor = env.ref("portauth_odoo.partner_keyboard_vendor")
standard = env.ref("portauth_odoo.product_standard_keyboard")
ergonomic = env.ref("portauth_odoo.product_ergonomic_keyboard")
purchase_order = env.ref("portauth_odoo.purchase_order_po_1001")
purchase_line = env.ref("portauth_odoo.purchase_order_line_standard_keyboard")

require(vendor.name == "Capstone Keyboard Supply", "unexpected vendor name")
require(vendor.supplier_rank > 0, "scenario partner is not a vendor")
require(
    env["res.partner"].search_count([("name", "=", vendor.name)]) == 1,
    "duplicate scenario vendor",
)

expected_products = (
    (standard, "KEYBOARD-STANDARD", "Standard keyboard", 50.0),
    (ergonomic, "KEYBOARD-ERGONOMIC", "Ergonomic keyboard", 80.0),
)
for product, code, name, expected_price in expected_products:
    require(product.default_code == code, f"unexpected product code for {name}")
    require(product.name == name, f"unexpected product name for {code}")
    require(isclose(product.list_price, expected_price), f"unexpected list price for {code}")
    require(
        env["product.product"].search_count([("default_code", "=", code)]) == 1,
        f"duplicate scenario product {code}",
    )
    supplier_prices = env["product.supplierinfo"].search(
        [("partner_id", "=", vendor.id), ("product_id", "=", product.id)]
    )
    require(len(supplier_prices) == 1, f"expected one supplier price for {code}")
    require(
        isclose(supplier_prices.price, expected_price),
        f"unexpected supplier price for {code}",
    )

require(purchase_order.name == "PO-1001", "unexpected purchase order number")
require(purchase_order.partner_id == vendor, "unexpected purchase order vendor")
require(purchase_order.state == "draft", "scenario purchase order is not a draft")
require(
    env["purchase.order"].search_count([("name", "=", "PO-1001")]) == 1,
    "duplicate scenario purchase order",
)
require(len(purchase_order.order_line) == 1, "purchase order must contain exactly one line")
require(purchase_order.order_line == purchase_line, "unexpected purchase order line")
require(purchase_line.product_id == standard, "unexpected product on purchase order")
require(isclose(purchase_line.product_qty, 1.0), "unexpected purchase quantity")
require(isclose(purchase_line.price_unit, 50.0), "unexpected purchase line price")

print("PASS: deterministic Odoo procurement scenario is present without duplicates.")
