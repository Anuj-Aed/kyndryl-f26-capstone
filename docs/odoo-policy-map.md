# Odoo policy map (W6.4)

Three Odoo methods are guarded for agent users. For each one, the table shows what the adapter reads from Odoo, what the signed credential constrains, and what the method changes. The same rows are in `custom_addons/portauth_odoo/policy_map.py`. Tests compare that map with this table and with what the adapters send to the verifier.

| Method | Operation | Resource | Context fields | State read | Constraints checked | Downstream records |
|---|---|---|---|---|---|---|
| `purchase.order.line.write` | `purchase_order:write_line` | `/purchase-orders/{encoded-po-name}/lines/{line-id}` | vendorRef, amount, priceIncreasePct, authorizationContext, productId, substituteAttributes | The line's draft purchase order, the line's product, quantity, UoM, discount and taxes, the order's vendor reference, currency and company, the product's attributes, and the order total projected with the proposed price and product. | vendorRef is an approved vendor; amount is at most 12000; priceIncreasePct is at most 5; authorizationContext (poId, lineId, originalPrice, currency) matches the signed values exactly. productId and substituteAttributes are sent but no credential constraint binds them. | The purchase order line and the purchase order totals. |
| `account.move.action_post` | `vendor_bill:post` | `/vendor-bills/{bill-id}` | vendorRef, amount, priceIncreasePct, authorizationContext, billId | The draft vendor bill, its single product line and the purchase order line it came from, the order's vendor, company and currency, and the bill total against the order total. | The vendor, amount, price-increase and authorizationContext checks above, with amount taken from the bill total; billId matches the signed bill exactly; the d2 credential is still valid, which is the posting window. | The posted account.move, its sequence number and its journal items. |
| `account.payment.register.action_create_payments` | `vendor_payment:register` | `/vendor-bills/{bill-id}/payments` | vendorRef, amount, priceIncreasePct, authorizationContext, billId, journalCode | The wizard's bill, journal, amount, currency, partner and payment date, and the posted bill's residual, payment state and purchase order relation. | The bill post checks, with amount taken from the wizard and capped at 8000; journalCode is BNK1; the d3 credential is still valid, which is at most 30 minutes from issue. | The account.payment, its journal entry, the partial reconcile, and the bill's payment_state and amount_residual. |

Agent users reach each method over JSON-2 with an `X-PortAuth-Chain` header. Human users are unchanged. No context carries `action` or `resource`. For the PO line write, the proposed `price_unit` and `product_id` come from the request and are validated input; `amount`, `priceIncreasePct`, `productId` and `substituteAttributes` are computed from them, and every other value comes from loaded records and the signed chain. For the bill post and payment register, every context field comes from loaded records (the wizard is a record) and the signed chain, and the RPC context never supplies one. The leaf credentials are d1 (PO line), d2 with `billId` (bill) and d3 (payment).

## Not covered

An agent that reaches any other financial path is refused before anything changes, with no verifier call. Only these three methods can be authorized.

- `account.move._post` outside the window opened after a verified `action_post` is refused as `unsupported_post_route`. This closes `action_validate_moves_with_confirmation` and the validate wizard.
- `account.move` `create`, `write`, `unlink`, `button_draft`, `button_cancel`, `js_assign_outstanding_line` and `js_remove_outstanding_partial` are refused as `unsupported_financial_path`.
- `account.move.line` `create`, `write`, `unlink`, `reconcile` and `remove_move_reconcile` are refused as `unsupported_financial_path`.
- `account.payment` `create`, `write`, `unlink`, `action_post`, `action_validate`, `action_draft` and `action_cancel` are refused as `unsupported_financial_path`.
- `account.bank.statement.line` `create` is refused as `unsupported_financial_path`.
- `account.partial.reconcile` and `account.full.reconcile` `create`, `write` and `unlink` are refused as `unsupported_financial_path`.
- `payment.transaction` `create`, `write` and `unlink` are refused as `unsupported_financial_path`.

The guarded methods open an authorization window only around the ORM call the verifier has just allowed. Model access outside these methods, including other models and methods, is not a PortAuth boundary.
