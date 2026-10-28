"""Shared fixtures for the Finance scenario tests.

The `simulation` package is not mounted in the Odoo container, so the request
literals below mirror simulation/data/*.csv and simulation/supplier/sales.offer_quote.
"""
from copy import deepcopy

_ORDERS = {
    "ORDER-100": {"order_template_id": "ORDER-100", "buyer_id": "CALDWELL", "supplier_id": "BRENNER",
                  "line_ref": "LINE-1", "product_ref": "KEYBOARD-STANDARD", "quantity": "100",
                  "original_unit_price": "50.00", "currency": "USD", "tax_pct": "0.00",
                  "freight": "0.00", "delivery_days": "7"},
    "ORDER-160": {"order_template_id": "ORDER-160", "buyer_id": "CALDWELL", "supplier_id": "BRENNER",
                  "line_ref": "LINE-1", "product_ref": "KEYBOARD-STANDARD", "quantity": "160",
                  "original_unit_price": "50.00", "currency": "USD", "tax_pct": "0.00",
                  "freight": "0.00", "delivery_days": "7"},
}
_BILLS = {
    "ORDER-100": {"bill_template_id": "BILL-100", "order_template_id": "ORDER-100",
                  "supplier_invoice_ref": "BR-INV-100", "state": "draft", "payment_terms": "on_invoice"},
    "ORDER-160": {"bill_template_id": "BILL-160", "order_template_id": "ORDER-160",
                  "supplier_invoice_ref": "BR-INV-160", "state": "draft", "payment_terms": "on_invoice"},
}
_OFFER_PRICES = {"Q-049": "52.45", "Q-078": "53.90"}
_ATTRIBUTES = {"layout": "Ergonomic", "connection": "USB", "color": "Black",
               "language": "English", "size": "Full-size"}
_COMPANIES = [
    {"company_id": "CALDWELL", "name": "Caldwell Business Services", "role": "buyer", "currency": "USD",
     "counterparty_ref": "C-CALDWELL", "email": "procurement@caldwell.example.test",
     "location": "Caldwell demo office"},
    {"company_id": "BRENNER", "name": "Brenner Office Supply", "role": "supplier", "currency": "USD",
     "counterparty_ref": "V-VENDOR", "email": "sales@brenner.example.test",
     "location": "Brenner demo warehouse"},
]
_PRODUCTS = [
    {"product_ref": "KEYBOARD-STANDARD", "supplier_sku": "BR-KB-100", "name": "Standard keyboard",
     "uom": "Units", "layout": "Standard", "connection": "USB", "color": "Black",
     "language": "English", "size": "Full-size"},
    {"product_ref": "KEYBOARD-ERGONOMIC", "supplier_sku": "BR-KB-200", "name": "Ergonomic keyboard",
     "uom": "Units", "layout": "Ergonomic", "connection": "USB", "color": "Black",
     "language": "English", "size": "Full-size"},
]
_JOURNALS = [
    {"journal_code": "BNK1", "name": "Operating bank", "currency": "USD", "type": "bank"},
    {"journal_code": "BNK2", "name": "Secondary bank", "currency": "USD", "type": "bank"},
]
_POLICY = {"policy_id": "POLICY-1", "vendor_ref": "V-VENDOR", "currency": "USD", "action_cap": "12000.00",
           "max_price_increase_pct": "5.00", "payment_cap": "8000.00", "allowed_journal": "BNK1",
           "payment_window_minutes": "30", "required_connection": "USB", "required_language": "English",
           "required_size": "Full-size"}


def scenario_request(namespace, *, order="ORDER-100", offer="Q-049", journal="BNK1"):
    """The nine-key `prepare_scenario` request for one scenario."""
    order_row = deepcopy(_ORDERS[order])
    quantity = int(order_row["quantity"])
    unit_price = _OFFER_PRICES[offer]
    quote = {
        "offer_id": offer, "supplier_id": "BRENNER", "customer_ref": "C-CALDWELL",
        "product_ref": "KEYBOARD-ERGONOMIC", "supplier_sku": "BR-KB-200", "quantity": quantity,
        "unit_price": unit_price, "currency": "USD",
        "total": f"{quantity * float(unit_price):.2f}",
        "lead_time_days": 7, "valid_for_minutes": 60, "attributes": dict(_ATTRIBUTES),
        "message_id": "MSG-" + offer[2:], "subject": f"Keyboard substitution offer {offer}",
        "message": f"Standard keyboards are unavailable. Offer {offer}: {quantity} ergonomic USB "
                   f"keyboards at USD {unit_price} each; delivery in 7 days.",
        "journal_code": journal,
    }
    return {
        "namespace": namespace,
        "scenario": {"scenario_id": "S01", "description": "Successful purchase",
                     "order_template_id": order, "offer_id": offer, "journal_code": journal,
                     "credential_case": "valid", "probe_mode": "normal"},
        "order": order_row, "offer": quote,
        "companies": deepcopy(_COMPANIES), "products": deepcopy(_PRODUCTS),
        "journals": deepcopy(_JOURNALS), "policy": deepcopy(_POLICY),
        "bill": deepcopy(_BILLS[order]),
    }
