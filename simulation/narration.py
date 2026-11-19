"""Plain-language presentation of observed actions; never makes authorization decisions."""
from decimal import Decimal


def dollars(value):
    return f"${Decimal(value):,.2f}"


ACTION_LABELS = {
    "amend": "Update Caldwell's purchase order",
    "accept": "Ask Brenner to accept the order",
    "post": "Finalize the supplier bill",
    "pay": "Record payment for the bill",
    "pay_repeat": "Check that a payment cannot be duplicated",
    "remit": "Tell Brenner about the payment",
}


def action_description(task, checkpoint):
    price, total = dollars(task.proposal['unit_price']), dollars(task.proposal['total'])
    quantity = task.proposal['quantity']
    return {
        "amend": f"Procurement asks to change Caldwell's order to {quantity} replacement keyboards at {price} each ({total} total). "
                 f"That is a {task.increase}% price increase. Caldwell's PortAuth checks the delegated permission before Odoo saves the change.",
        "accept": f"Send the order for {quantity} keyboards ({total}) to Brenner with the same proof of permission. "
                  "Brenner's Odoo deployment uses the shared PortAuth addon and its own verifier configuration to check the request before accepting the order.",
        "post": f"Accounts Payable has matched the supplier's accepted order to this bill for {total}. "
                "Ask Caldwell's Odoo to finalize it in accounting, after PortAuth checks permission. The bill will still need to be paid.",
        "pay": f"Payments asks Caldwell's Odoo to record a {total} payment using bank account {task.proposal['journal_code']}. "
               "PortAuth checks the amount, permitted account and time limit first. This demo does not transfer money through a bank.",
        "pay_repeat": "Send exactly the same payment request again, with its original request identifier. "
                      "Odoo should recognize the earlier payment and return it without creating a second payment.",
        "remit": f"Tell Brenner that Caldwell has recorded the {total} payment, including references to the payment. "
                 "Brenner's Odoo deployment uses the shared PortAuth addon and its own verifier configuration before saving this payment notice.",
    }[checkpoint]


def action_result(task, checkpoint, result, after):
    """Call only after the returned outcome and saved business state are verified."""
    company = 'Brenner' if checkpoint in {'accept', 'remit'} else 'Caldwell'
    if result.status == 'DENY':
        reasons = {
            'priceIncreasePct': f"The requested {task.increase}% price increase is above Procurement's 5% limit.",
            'amount': f"The requested {dollars(task.proposal['total'])} exceeds Payments' $8,000.00 limit.",
            'journalCode': f"The request uses bank account {task.proposal['journal_code']}, but Payments is only allowed to use BNK1.",
            'credential_expired': "The permission has expired, so it can no longer be used.",
            'signature_invalid': "The proof of permission was changed after it was signed, so it cannot be trusted.",
            'untrusted_issuer': "Brenner does not trust the organization that issued this proof of permission.",
            'billId': "The permission is for a different bill.",
        }
        reason = reasons.get(result.constraint, "The request did not meet the authorization rules.")
        unchanged = {
            'amend': "Caldwell's purchase order is unchanged.",
            'accept': "Brenner did not accept or create a supplier order.",
            'post': "The bill is still a draft and has not been finalized.",
            'pay': "No payment was created; the bill remains unpaid.",
            'pay_repeat': "No additional payment was created.",
            'remit': "Brenner did not save a payment notice.",
        }[checkpoint]
        return f"{company} blocked the request. {reason} {unchanged}"
    total = dollars(task.proposal['total'])
    return {
        'amend': f"Caldwell approved the change and saved the purchase order at {dollars(after['po_unit_price'])} per keyboard.",
        'accept': f"Brenner independently approved the request and saved its accepted order for {total}.",
        'post': f"Caldwell finalized the {total} bill in accounting. Its outstanding balance is {dollars(after['bill_residual'])}.",
        'pay': f"Caldwell recorded one payment for {total}. The bill now has no outstanding balance. No real bank transfer was made.",
        'pay_repeat': "Odoo recognized the original payment and returned the same result. There is still only one payment; the bill was not paid twice.",
        'remit': f"Brenner approved and saved the notice of Caldwell's {total} payment. This confirms that Brenner received the notice; it does not confirm money arrived in its bank account.",
    }[checkpoint]
