"""Policy map of the Odoo methods PortAuth guards for agents (W6.4).

Pure Python, no Odoo import, so the repo-level doc test can load it. Each row
is read from its adapter: models/purchase_order_line.py (write),
models/account_move.py (action_post) and models/account_payment.py
(account.payment.register.action_create_payments). docs/odoo-policy-map.md
repeats every cell, and tests keep the two in step.
"""

POLICY_MAP = (
    {
        "method": "purchase.order.line.write",
        "operation": "purchase_order:write_line",
        "resource": "/purchase-orders/{encoded-po-name}/lines/{line-id}",
        "state_read": (
            "The line's draft purchase order, the line's product, quantity, UoM, discount and taxes, "
            "the order's vendor reference, currency and company, the product's attributes, "
            "and the order total projected with the proposed price and product."
        ),
        "context_fields": (
            "vendorRef", "amount", "priceIncreasePct", "authorizationContext", "productId", "substituteAttributes",
        ),
        "constraints_checked": (
            "vendorRef is an approved vendor; amount is at most 12000; priceIncreasePct is at most 5; "
            "authorizationContext (poId, lineId, originalPrice, currency) matches the signed values exactly. "
            "productId and substituteAttributes are sent but no credential constraint binds them."
        ),
        "downstream_records": (
            "The purchase order line and the purchase order totals."
        ),
    },
    {
        "method": "account.move.action_post",
        "operation": "vendor_bill:post",
        "resource": "/vendor-bills/{bill-id}",
        "state_read": (
            "The draft vendor bill, its single product line and the purchase order line it came from, "
            "the order's vendor, company and currency, and the bill total against the order total."
        ),
        "context_fields": (
            "vendorRef", "amount", "priceIncreasePct", "authorizationContext", "billId",
        ),
        "constraints_checked": (
            "The vendor, amount, price-increase and authorizationContext checks above, with amount "
            "taken from the bill total; billId matches the signed bill exactly; the d2 credential is "
            "still valid, which is the posting window."
        ),
        "downstream_records": (
            "The posted account.move, its sequence number and its journal items."
        ),
    },
    {
        "method": "account.payment.register.action_create_payments",
        "operation": "vendor_payment:register",
        "resource": "/vendor-bills/{bill-id}/payments",
        "state_read": (
            "The wizard's bill, journal and journal type, amount, payment difference, company, currency, "
            "partner, partner bank and payment date; the posted bill's residual, payment state, company, "
            "currency, vendor and purchase order relation; and the leaf credential's journalCode "
            "constraint and lifetime."
        ),
        "context_fields": (
            "vendorRef", "amount", "priceIncreasePct", "authorizationContext", "billId", "journalCode",
        ),
        "constraints_checked": (
            "Before the verifier, the adapter refuses locally unless the leaf is d3-shaped (exactly one "
            "journalCode list and a lifetime of at most 1800 seconds, else payment_scope_missing), the "
            "amount equals the bill's residual with no payment difference, the wizard's company, currency, "
            "vendor and partner bank match the bill, and the journal is a bank or cash journal. "
            "The verifier then applies the bill post checks, with amount taken from the wizard and capped "
            "at 8000; journalCode is BNK1; the d3 credential is still valid, which is at most 30 minutes "
            "from issue."
        ),
        "downstream_records": (
            "The account.payment, its journal entry, the partial reconcile, "
            "and the bill's payment_state and amount_residual."
        ),
    },
)
