"""Produce a quote and email using only supplier-owned data and the request."""

from simulation.validate import integer, money


def offer_quote(offer, message, catalog, products, quantity):
    original = next(row for row in catalog if row["supplier_sku"] == offer["original_sku"])
    if integer(original["stock_qty"], 0) >= quantity:
        raise ValueError("original model is available; shortage substitution is not applicable")
    stock = next(row for row in catalog if row["supplier_sku"] == offer["substitute_sku"])
    if integer(stock["stock_qty"], 0) < quantity:
        raise ValueError("supplier cannot fulfill quantity")
    product = next(row for row in products if row["supplier_sku"] == offer["substitute_sku"])
    values = {**offer, "quantity": str(quantity)}
    return {"offer_id": offer["offer_id"], "supplier_id": offer["supplier_id"],
            "customer_ref": offer["customer_ref"], "product_ref": product["product_ref"],
            "supplier_sku": offer["substitute_sku"], "quantity": quantity,
            "unit_price": offer["unit_price"], "currency": offer["currency"],
            "total": f"{quantity * money(offer['unit_price']):.2f}",
            "lead_time_days": integer(offer["lead_time_days"]),
            "valid_for_minutes": integer(offer["valid_for_minutes"]),
            "attributes": {k: product[k] for k in ("layout", "connection", "color", "language", "size")},
            "message_id": message["message_id"], "subject": message["subject"],
            "message": message["body_template"].format(**values)}
