from decimal import Decimal

from portauth_chain.profiles import d2_claims
from simulation.clients import IntegrationError


def post(task):
    task.events.emit(task.id, "Caldwell / Procurement", "HANDOFF", "Accepted supplier order → Accounts Payable; remove PO-write authority")
    task.delegate("procurement", "ap", d2_claims)
    state = task.backend.snapshot(task.binding)
    if state["order_count"] != 1 or Decimal(state["bill_total"]) != Decimal(task.proposal["total"]):
        raise IntegrationError("AP could not match the bill to the accepted supplier order")
    return task.perform("post", "Caldwell / AP", "Odoo", f"Post the exact linked draft bill for ${task.proposal['total']}")
