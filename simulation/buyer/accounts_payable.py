from decimal import Decimal

from portauth_chain.profiles import d3_claims
from simulation.clients import IntegrationError
from simulation.task import checked_snapshot


def post(task):
    task.require_role("ap", bill_bound=True)
    task.require_committed("amend", "accept")
    state = checked_snapshot(task.backend, task.binding)
    total = Decimal(task.proposal["total"])
    if (state["order_count"] != 1 or state["bill_state"] != "draft"
            or state["posted_bill_count"] != 0 or state["payment_count"] != 0
            or Decimal(state["bill_total"]) != total or Decimal(state["bill_residual"]) != total
            or Decimal(state["supplier_total"]) != total):
        raise IntegrationError("AP could not match the bill to the accepted supplier order")
    if not task.perform("post", "Caldwell / Accounts Payable", "Odoo"):
        return False
    task.delegate("ap", "payments", d3_claims)
    task.require_role("payments", bill_bound=True)
    task.events.emit(task.id, "Caldwell / Accounts Payable", "HANDOFF",
                     "Payments now has limited permission to pay this bill and notify Brenner. The amount, bank account and expiry restrictions will be checked again when it acts.")
    return True
